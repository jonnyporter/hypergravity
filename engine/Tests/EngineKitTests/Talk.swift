import CoreServices
import Foundation
import os
@testable import EngineKit

/// What the engine writes, without a type for every answer.
@dynamicMemberLookup
enum JSON: Decodable, Sendable, Equatable {
    case null, bool(Bool), number(Double), text(String), list([JSON]), object([String: JSON])

    init(from decoder: any Decoder) throws {
        let value = try decoder.singleValueContainer()
        if value.decodeNil() { self = .null } else if let found = try? value.decode(Bool.self) { self = .bool(found) }
        else if let found = try? value.decode(Double.self) { self = .number(found) } else if let found = try? value.decode(String.self) { self = .text(found) }
        else if let found = try? value.decode([JSON].self) { self = .list(found) } else { self = .object(try value.decode([String: JSON].self)) }
    }

    subscript(dynamicMember name: String) -> JSON { if case .object(let fields) = self { fields[name] ?? .null } else { .null } }
    subscript(_ index: Int) -> JSON { items.indices.contains(index) ? items[index] : .null }
    var items: [JSON] { if case .list(let items) = self { items } else { [] } }
    var words: String? { if case .text(let text) = self { text } else { nil } }
    var whole: Int? { if case .number(let number) = self { Int(number) } else { nil } }
    var isTrue: Bool { if case .bool(true) = self { true } else { false } }
    var isFalse: Bool { if case .bool(false) = self { true } else { false } }
    var isNull: Bool { if case .null = self { true } else { false } }
}

/// A real repository and an engine to ask about it.
final class Talk: Sendable {
    let base: URL
    let engine: Engine
    private let written: OSAllocatedUnfairLock<[JSON]>
    private let count = OSAllocatedUnfairLock(initialState: 0)

    /// The shell knows `commit <title>`, a minute after the last one, and `copy <branch>`, which makes a folder next to the repository.
    static let helpers = """
    tick() {
      local now=$(( $(cat $TALK/clock 2>/dev/null || date -v-2H +%s) + 60 )); print $now > $TALK/clock
      export GIT_AUTHOR_DATE="@$now +0000" GIT_COMMITTER_DATE="@$now +0000"
    }
    commit() { tick; git add -A; git commit -q -m "$1"; }
    copy() { git worktree add -q -b $1 ../$1 main; }
    """

    init(_ script: String = "") throws {
        let base = FileManager.default.temporaryDirectory.resolvingSymlinksInPath().appendingPathComponent("engine-\(UUID().uuidString.prefix(8))", isDirectory: true)
        try FileManager.default.createDirectory(at: base.appendingPathComponent("repo"), withIntermediateDirectories: true)
        let written = OSAllocatedUnfairLock<[JSON]>(initialState: [])
        engine = try Engine(store: base.appendingPathComponent("store")) { data in
            guard let line = try? JSONDecoder().decode(JSON.self, from: data) else { return }
            written.withLock { $0.append(line) }
        }
        (self.base, self.written) = (base, written)
        try run("git init -q -b main .; print -l one two three four five six seven > numbers.txt; print hello > hello.txt; commit 'Start'\n" + script)
    }

    deinit { try? FileManager.default.removeItem(at: base) }

    func path(_ name: String = "repo") -> String { base.appendingPathComponent(name).path }

    @discardableResult
    func run(_ script: String, in folder: String = "repo") throws -> String {
        let process = Process(), output = Pipe()
        process.executableURL = URL(fileURLWithPath: "/bin/zsh")
        process.arguments = ["-f", "-e", "-c", Self.helpers + "\n" + script]
        process.currentDirectoryURL = base.appendingPathComponent(folder)
        var environment = ProcessInfo.processInfo.environment.filter { !$0.key.hasPrefix("GIT_") }
        environment["GIT_CONFIG_GLOBAL"] = "/dev/null"
        environment["TALK"] = base.path
        for role in ["AUTHOR", "COMMITTER"] {
            environment["GIT_\(role)_NAME"] = "Test"
            environment["GIT_\(role)_EMAIL"] = "test@example.invalid"
        }
        process.environment = environment
        process.standardOutput = output
        try process.run()
        let data = output.fileHandleForReading.readDataToEndOfFile()
        process.waitUntilExit()
        guard process.terminationStatus == 0 else { throw Trouble("The script failed: \(script)") }
        return String(decoding: data, as: UTF8.self).trimmingCharacters(in: .whitespacesAndNewlines)
    }

    func newNumber() -> Int { count.withLock { $0 += 1; return $0 } }

    /// Everything that was said, or only what belongs to one question.
    func said(to id: Int? = nil) -> [JSON] { written.withLock { $0 }.filter { id == nil || $0.id.whole == id } }

    func send(_ question: [String: Any]) async {
        let line = String(decoding: try! JSONSerialization.data(withJSONObject: question), as: UTF8.self)
        await engine.take(line)
    }

    /// Asks one question and waits for its answer.
    func ask(_ what: String, _ fields: [String: Any] = [:]) async -> JSON {
        let id = newNumber()
        await send(fields.merging(["id": id, "do": what]) { $1 })
        await engine.settle()
        return said(to: id).last { $0.event.isNull } ?? .null
    }

    func waits(seconds: Double = 10, until isSo: () -> Bool) async -> Bool {
        let end = Date().addingTimeInterval(seconds)
        while Date() < end {
            if isSo() { return true }
            try? await Task.sleep(for: .milliseconds(20))
        }
        return isSo()
    }
}

/// What the system itself tells of a folder, next to what the engine makes of it.
final class SystemTells: @unchecked Sendable {
    private final class Heard: @unchecked Sendable {
        let lock = NSLock()
        var paths: Set<String> = []
        var isAll = false
    }

    private let heard = Heard()
    private let stream: FSEventStreamRef

    init(_ folder: String) {
        var info = FSEventStreamContext(version: 0, info: Unmanaged.passUnretained(heard).toOpaque(), retain: nil, release: nil, copyDescription: nil)
        stream = FSEventStreamCreate(nil, { _, info, _, paths, flags, _ in
            guard let info, let list = Unmanaged<CFArray>.fromOpaque(paths).takeUnretainedValue() as? [String] else { return }
            let heard = Unmanaged<Heard>.fromOpaque(info).takeUnretainedValue()
            heard.lock.withLock {
                heard.paths.formUnion(list)
                if list.indices.contains(where: { flags[$0] & UInt32(kFSEventStreamEventFlagMustScanSubDirs) != 0 }) { heard.isAll = true }
            }
        }, &info, [folder] as CFArray, FSEventsGetCurrentEventId(), 0.1, FSEventStreamCreateFlags(kFSEventStreamCreateFlagFileEvents | kFSEventStreamCreateFlagUseCFTypes))!
        FSEventStreamSetDispatchQueue(stream, DispatchQueue(label: "test.system"))
        FSEventStreamStart(stream)
    }

    func hasTold(of path: String) -> Bool {
        let folder = realPath((path as NSString).deletingLastPathComponent)
        return heard.lock.withLock { heard.isAll || heard.paths.contains(folder + "/" + (path as NSString).lastPathComponent) }
    }

    deinit {
        FSEventStreamStop(stream)
        FSEventStreamInvalidate(stream)
        FSEventStreamRelease(stream)
    }
}
