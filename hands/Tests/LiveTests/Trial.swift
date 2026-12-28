import AppKit
import Presence
import Testing
@testable import HandsKit

/// The person at this Mac, as far as a test plays them. The windows and the app in front are the real ones.
final class Person: Senses, @unchecked Sendable {
    private let lock = NSLock()
    private let real = RealSenses()
    private var said = Said()

    struct Said {
        var keys: UInt32 = 0
        var clicks: UInt32 = 0
        var moves: UInt32 = 0
        var pointer = CGPoint(x: -50, y: -50)
        var isEscapeDown = false
        var isLocked = false
        var isSecureInput = false
        var idle = 100.0
        /// Plays that this app is in front, so that none has to be.
        var front: pid_t?
        /// Plays that only this app has windows, so that nothing has to lie on top of the others.
        var only: pid_t?
        /// A window that lies over all others.
        var above: ScreenWindow?
    }

    func does(_ change: (inout Said) -> Void) { lock.withLock { change(&said) } }
    private var now: Said { lock.withLock { said } }

    var keys: UInt32 { now.keys }
    var clicks: UInt32 { now.clicks }
    var moves: UInt32 { now.moves }
    var idle: Double { now.idle }
    var sinceClick: Double { now.idle }
    var pointer: CGPoint { now.pointer }
    var isEscapeDown: Bool { now.isEscapeDown }
    var isCommandDown: Bool { false }
    var isLocked: Bool { now.isLocked }
    var isSecureInput: Bool { now.isSecureInput }
    var front: pid_t? { now.front ?? real.front }
    var windows: [ScreenWindow] {
        let now = now
        return [now.above].compactMap { $0 } + real.windows.filter { now.only == nil || $0.pid == now.only }
    }
    func app(at point: CGPoint) -> pid_t? {
        if let above = now.above, above.frame.contains(point) { return above.pid }
        return real.app(at: point)
    }
}

extension Trait where Self == ConditionTrait {
    /// Belongs to every suite that starts the test app. Without it the app itself refuses to start.
    static var onAFreeMac: Self { .enabled(Comment(rawValue: FreeMac.reason)) { FreeMac.isFree } }
}

/// Not too many test apps at once, each with a corner of its own.
actor Corners {
    static let shared = Corners()
    private var free = [0, 1, 2, 3]
    private var waiting: [CheckedContinuation<Int, Never>] = []

    func take() async -> Int {
        if let corner = free.popLast() { return corner }
        return await withCheckedContinuation { waiting.append($0) }
    }

    func giveBack(_ corner: Int) {
        if waiting.isEmpty { free.append(corner) } else { waiting.removeFirst().resume(returning: corner) }
    }
}

/// Looks all the time whether the test app is in front. If it ever is, it ends at once, and the person has theirs back.
final class FrontWatcher: @unchecked Sendable {
    private let lock = NSLock()
    private var seen = false
    private var isOver = false

    init(_ app: pid_t) {
        Thread.detachNewThread { [self] in
            while !lock.withLock({ isOver }) {
                if Self.front == app {
                    kill(app, SIGKILL)
                    lock.withLock { seen = true }
                }
                usleep(5_000)
            }
        }
    }

    static var front: pid_t? { NSWorkspace.shared.frontmostApplication?.processIdentifier }

    /// How often the person pressed a key or a button until now. If they did, they may have changed the app in front.
    static var touches: UInt32 {
        let source = CGEventSourceStateID.hidSystemState
        return CGEventSource.counterForEventType(source, eventType: .keyDown) &+ CGEventSource.counterForEventType(source, eventType: .leftMouseDown)
    }

    func end() -> Bool { lock.withLock { isOver = true; return seen } }
}

/// One test: the test app, and hands that may see nothing else.
final class Trial: @unchecked Sendable {
    let app: Program
    let corner: Int
    let person = Person()
    private(set) var hands: Hands!
    let said = Lines<Answer>()
    private let lock = NSLock()
    private var count = 0

    /// One line of the hands.
    struct Answer: @unchecked Sendable, Decodable {
        var id: Int?
        var event: String?
        var by: String?
        var sessions: [String]?
        var error: Trouble?
        var line = Data()
        private enum CodingKeys: String, CodingKey { case id, event, by, sessions, error }
    }

    /// Runs a test with an app of its own, and checks that nobody lost the front to it.
    static func run(_ arguments: String..., tab: String? = nil, isAllowed: Bool = true, _ work: (Trial) async throws -> Void) async throws {
        let corner = await Corners.shared.take()
        let front = FrontWatcher.front, touches = FrontWatcher.touches
        let trial = try await Trial(corner, arguments)
        let watcher = FrontWatcher(trial.app.pid)
        var failure: (any Error)?
        do {
            if isAllowed {
                try await trial.ask("allow")
                // Without words, so that nothing appears in the menu bar of the person.
                try await trial.ask("watch")
            }
            if let tab { try await trial.open(tab: tab) }
            try await work(trial)
        } catch { failure = error }
        _ = try? await trial.ask("watch", ["on": false])
        await trial.app.end()
        #expect(!watcher.end(), "The test app was in front.")
        #expect(FrontWatcher.front == front || FrontWatcher.touches != touches, "Another app is in front than before.")
        await Corners.shared.giveBack(corner)
        if let failure { throw failure }
    }

    private init(_ corner: Int, _ arguments: [String]) async throws {
        self.corner = corner
        app = try Program(Built.testApp, ["--corner", "\(corner)"] + arguments)
        let said = said, person = person
        hands = await Hands(only: Rules.testApp, senses: person, pictures: RealPictures()) { data in
            if var answer = try? JSONDecoder().decode(Answer.self, from: data) {
                answer.line = data
                said.add(answer)
            }
        }
        _ = try #require(await app.lines.first { $0["did"] == "ready" }, "The test app did not start.")
        // macOS knows its name a moment later.
        for _ in 0..<200 where NSRunningApplication(processIdentifier: app.pid)?.bundleIdentifier != Rules.testApp {
            try await Task.sleep(for: .milliseconds(10))
        }
    }

    // MARK: Asking the hands

    @discardableResult
    func ask<Good: Decodable>(_ what: String, _ given: [String: Value] = [:], as type: Good.Type = Nothing.self) async throws -> Good {
        let id = lock.withLock { count += 1; return count }
        let line: [String: Value] = ["id": .number(Double(id)), "do": .text(what), "session": "a", "app": .text(Rules.testApp)]
        // The app of this test, because others run at the same time.
        let all = line.merging(["pid": .number(Double(app.pid))]) { $1 }.merging(given) { $1 }
        hands.take(try JSONEncoder().encode(all))
        let answer = try #require(await said.first(within: 30) { $0.id == id }, "No answer to \(what).")
        if let error = answer.error { throw error }
        return try JSONDecoder().decode(Whole<Good>.self, from: answer.line).ok
    }

    /// Escape three times, as fast as a person does it.
    func escape() async throws {
        for _ in 0..<3 {
            person.does { $0.isEscapeDown = true }
            try await Task.sleep(for: .milliseconds(60))
            person.does { $0.isEscapeDown = false }
            try await Task.sleep(for: .milliseconds(60))
        }
    }

    /// Nobody waits for the last answer any more.
    func cancel() throws { hands.take(try JSONEncoder().encode(["id": .number(Double(lock.withLock { count })), "do": "cancel"] as [String: Value])) }

    struct Nothing: Decodable {}
    private struct Whole<Good: Decodable>: Decodable { var ok: Good }

    func look(_ window: Int? = nil) async throws -> WindowState {
        try await ask("look", window.map { ["window": .number(Double($0))] } ?? [:], as: WindowState.self)
    }

    @discardableResult
    func step(_ what: String, _ given: [String: Value]) async throws -> StepAnswer {
        try await ask(what, ["window": 1].merging(given) { $1 }, as: StepAnswer.self)
    }

    func open(tab: String) async throws {
        let now = try await look()
        try await step("press", ["thing": now.n("tab", tab)])
    }

    // MARK: Asking the test app

    func tell(_ what: String, _ to: String = "") async throws { try app.send(["do": .text(what), "to": .text(to)]) }

    func state() async throws -> Value {
        try await tell("state")
        return try #require(await app.lines.first { $0["state"] != nil }?["state"])
    }

    /// Waits until the test app says that something happened in it.
    func happened(_ what: String, within seconds: Double = 3) async -> Value? { await app.lines.first(within: seconds) { $0["did"] == .text(what) } }
}

extension WindowState {
    /// The number of a thing, by its role and its name, or how that begins.
    func n(_ role: String, _ name: String = "") -> Value { .number(Double(thing(role, name)?.n ?? 0)) }
    func thing(_ role: String, _ name: String = "") -> Thing? {
        let some = things.filter { $0.role == role }
        return some.first { $0.name == name } ?? some.first { $0.name.hasPrefix(name) }
    }
}

/// Checks that something is refused, and for the right reason.
func refuses(_ why: Trouble.Why, _ what: String = "", at place: SourceLocation = #_sourceLocation, _ work: () async throws -> Void) async {
    do {
        try await work()
        Issue.record("Nothing was refused. \(what)", sourceLocation: place)
    } catch let trouble as Trouble {
        #expect(trouble.why == why, "\(trouble.text) \(what)", sourceLocation: place)
    } catch {
        Issue.record(error, sourceLocation: place)
    }
}
