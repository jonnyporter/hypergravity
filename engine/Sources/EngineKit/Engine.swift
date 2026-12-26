import DeckelCore
import Foundation

/// Answers questions that come as lines of JSON, side by side, until there are no more.
public actor Engine {
    typealias Answer = any Encodable & Sendable

    let core: DeckelCoordinator
    private let output: Output
    private var open: [Int: Task<Void, Never>] = [:]
    var activePartLocks: Set<String> = []
    var partWaiters: [String: [CheckedContinuation<Void, Never>]] = [:]
    var watcher: WorktreeWatcher?

    /// - Parameter room: where programs that run checks see how many there are already.
    public init(store: URL, room: URL) throws {
        try self.init(store: store, room: room) { data in
            var rest = data[...]
            while !rest.isEmpty {
                let count = rest.withUnsafeBytes { Darwin.write(STDOUT_FILENO, $0.baseAddress, $0.count) }
                if count > 0 { rest = rest.dropFirst(count) } else if errno != EINTR { return }
            }
        }
    }

    init(store: URL, room: URL? = nil, write: @escaping @Sendable (Data) -> Void) throws {
        core = try DeckelCoordinator(baseDirectoryURL: store, checkRoom: room)
        output = Output(write: write)
    }

    public func take(_ line: String) {
        guard !line.allSatisfy(\.isWhitespace) else { return }
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let rawLine = Data(line.utf8)
        let question: Question
        do {
            question = try decoder.decode(Question.self, from: rawLine)
        } catch {
            struct Number: Decodable { var id: Int? }
            let id = (try? decoder.decode(Number.self, from: rawLine))?.id
            return output.send(Reply(id: id, error: "This line is not a question."))
        }
        if question.do == "cancel" {
            if let id = question.id { open[id]?.cancel() }
            return
        }
        guard let id = question.id, open[id] == nil else {
            return output.send(Reply(id: question.id, error: "A question needs a number of its own."))
        }
        open[id] = Task {
            do {
                let answer = try await self.answer(question, id: id, rawLine: rawLine)
                output.send(Reply(id: id, ok: answer))
            } catch is CancellationError {
                output.send(Reply(id: id, error: "Stopped."))
            } catch {
                output.send(Reply(id: id, error: Task.isCancelled ? "Stopped." : error.localizedDescription, why: (error as? Trouble)?.why))
            }
            open[id] = nil
        }
    }

    /// Stops what runs, and waits until it has ended.
    public func close() async {
        watcher = nil
        let left = Array(open.values)
        for task in left { task.cancel() }
        for task in left { await task.value }
        output.finish()
    }

    /// Waits until everything asked so far is answered.
    func settle() async {
        for task in Array(open.values) { await task.value }
        output.finish()
    }

    nonisolated func tell(_ id: Int?, _ event: String, text: String? = nil, path: String? = nil) {
        output.send(Event(id: id, event: event, text: text, path: path))
    }

    private func answer(_ question: Question, id: Int, rawLine: Data) async throws -> Answer {
        switch question.do {
        case "facts": try await facts(question)
        case "touched": try await touched(question)
        case "clashes": try await clashes(question)
        case "clash": try await clash(question)
        case "parts": try await parts(question, rawLine: rawLine)
        case "undo_part": try await undoPart(question, rawLine: rawLine)
        case "checks": try await checks(question)
        case "run_check": try await runCheck(question, id: id)
        case "save_check": try await saveCheck(question)
        case "forget_check": try await forgetCheck(question)
        case "project": try await project(question)
        case "piece": try await piece(question)
        case "running": try await running(question)
        case "stop": try await stop(question)
        case "saved": try await saved(question)
        case "save": try await save(question)
        case "look_back": try await lookBack(question)
        case "go_back": try await goBack(question)
        case "watch": try await watch(question)
        default: throw Trouble("Nobody here knows “\(question.do)”.")
        }
    }
}

struct Nothing: Encodable, Sendable {}

private struct Reply: Encodable {
    var id: Int?
    var ok: Engine.Answer?
    var error: String?
    var why: Trouble.Why?

    enum CodingKeys: CodingKey { case id, ok, error, why }

    func encode(to encoder: any Encoder) throws {
        var container = encoder.container(keyedBy: CodingKeys.self)
        try container.encodeIfPresent(id, forKey: .id)
        try container.encodeIfPresent(error, forKey: .error)
        try container.encodeIfPresent(why, forKey: .why)
        if let ok { try ok.encode(to: container.superEncoder(forKey: .ok)) }
    }
}

private struct Event: Encodable {
    var id: Int?
    var event: String
    var text: String?
    var path: String?
}

/// Writes whole lines, one after another, without holding up whoever has something to say.
private final class Output: Sendable {
    private let queue = DispatchQueue(label: "net.oovra.hypergravity.engine.output")
    private let write: @Sendable (Data) -> Void

    init(write: @escaping @Sendable (Data) -> Void) { self.write = write }

    func send(_ message: some Encodable) {
        let encoder = JSONEncoder()
        encoder.keyEncodingStrategy = .convertToSnakeCase
        encoder.dateEncodingStrategy = .iso8601
        encoder.outputFormatting = .withoutEscapingSlashes
        guard var data = try? encoder.encode(message) else { return }
        data.append(0x0A)
        queue.async { [write, data] in write(data) }
    }

    func finish() { queue.sync {} }
}
