import Combine
import Foundation
import SwiftUI
import Testing
@testable import Shared

struct SessionGroupTests {
    @MainActor @Test func tenSecondsOfStreaming() throws {
        let config = ConnectionConfig(macName: "Mac", lanURL: "http://127.0.0.1:9", token: "test")
        let socket = SessionSocket(sessionID: "s", apiClient: APIClient(config: config))
        let status = Data(#"{"type":"status","state":"streaming","started_at":"2026-01-05T15:00:00Z"}"#.utf8)
        let cache = SessionGroups.Cache()
        var sessions = [try Made.session("s", work: work("working", "thinking"))]
        var builds = 0
        var changes = 0
        // Drive one body per publication without a window or SwiftUI coalescing.
        struct Status: View {
            let socket: SessionSocket
            let count: () -> Void

            var body: some View {
                let _ = count()
                Text(verbatim: socket.statusDetail ?? socket.agentState.rawValue)
            }
        }
        let row = Status(socket: socket) { changes += 1 }
        let watch = socket.objectWillChange.sink { _ = row.body }
        defer { watch.cancel() }
        for tick in 0..<600 {
            socket.handleIncomingData(status)
            let previous = sessions
            sessions[0].work?.line = "Line \(tick)"
            cache.changed(from: previous, to: sessions)
            let list = cache.groups(order: .state) {
                builds += 1
                return SessionGroups(sessions)
            }
            #expect(list[.working].first?.work?.line == "Line \(tick)")
            #expect(previous != sessions)
        }
        #expect(socket.agentState == .streaming)
        #expect(changes == 2)
        #expect(builds == 1)
    }

    @MainActor @Test func repeatedStreamingStatusDoesNotFlushEveryToken() {
        let config = ConnectionConfig(macName: "Mac", lanURL: "http://127.0.0.1:9", token: "test")
        let socket = SessionSocket(sessionID: "s", apiClient: APIClient(config: config))
        let status = Data(#"{"type":"status","state":"streaming"}"#.utf8)
        socket.handleIncomingData(status)
        socket.handleIncomingData(Data(#"{"type":"message_created","message":{"id":"m","session_id":"s","role":"assistant","content":"A"}}"#.utf8))
        let token = Data(#"{"type":"content_delta","message_id":"m","delta":"b"}"#.utf8)
        for _ in 0..<100 {
            socket.handleIncomingData(token)
            socket.handleIncomingData(status)
        }
        #expect(socket.messages.last?.content == "A")
        socket.handleIncomingData(Data(#"{"type":"status","state":"thinking"}"#.utf8))
        #expect(socket.messages.last?.content == "A" + String(repeating: "b", count: 100))
    }

    @MainActor @Test func replacingAWorkingLineKeepsEveryListConsistent() throws {
        for order in ListOrder.allCases {
            let cache = SessionGroups.Cache()
            var rows = [
                try Made.session("one", work: work("working", "thinking"), with: ["pinned": true]),
                try Made.session("two", work: work("working", "thinking"))
            ]
            _ = cache.groups(order: order) { SessionGroups(rows, order: order) }
            func check(_ update: (inout [SessionSummary]) throws -> Void) rethrows {
                let previous = rows
                try update(&rows)
                cache.changed(from: previous, to: rows)
                let fresh = SessionGroups(rows, order: order)
                #expect(cache.groups(order: order) { fresh } == fresh)
            }
            check { $0[0].work?.line = "First" }
            check { $0[1].work?.line = "Second" }
            try check { $0[1].work = try work("working", "thinking", order: 3) }
            try check { $0[0].work = try work("ready", "answered") }
            check { $0[1].laterUntil = "needs_you" }
            check { $0.removeLast() }
        }
    }

    @MainActor @Test func languageChangeRefreshesCachedGroupTitlesAndCounts() throws {
        let cache = SessionGroups.Cache()
        let sessions = [try Made.session("one", work: work("ready", "answered"))]
        func read() -> String? {
            cache.groups(order: .state) { SessionGroups(sessions) }.groups.first?.title
        }
        #expect(read() == "Ready")
        AppLanguage.$override.withValue(("de", ["List.ready": "[Ready]", "Summary.ready.one": "[{1} ready]"])) {
            #expect(read() == "[Ready]")
            #expect(SessionGroups.planSummary(for: sessions) == "[1 ready]")
        }
        #expect(read() == "Ready")
    }


    @Test func spotlightReadsEachActiveDateOnce() throws {
        let rows = try [
            Made.session("a", updated: "1"), Made.session("b", updated: "2"),
            Made.session("c", updated: "3", with: ["archived_at": "4"]), Made.session("d", updated: "bad")
        ]
        var reads = 0
        let ordered = SessionGroups.newest(rows, limit: 2) { value in
            reads += 1
            return Double(value).map { Date(timeIntervalSince1970: $0) }
        }
        #expect(ordered.map(\.id) == ["b", "a"])
        #expect(reads == 3)
    }

    @Test func eachLaterDateIsReadOnce() throws {
        let sessions = try (0..<100).map { try Made.session(String($0), with: ["later_until": String(100 - $0)]) }
        var reads = 0
        let later = SessionGroups.orderedLater(sessions) { value in
            reads += 1
            return Double(value).map { Date(timeIntervalSince1970: $0) }
        }
        #expect(reads == sessions.count)
        #expect(later.map(\.id) == sessions.reversed().map(\.id))
    }

    @MainActor @Test func repeatedDrawsReuseTheSameSessionOrder() throws {
        let cache = SessionGroups.Cache()
        let ready = try work("ready", "answered")
        let sessions = try (0..<2_000).map { try Made.session("s\($0)", work: ready) }
        var builds = 0
        func read(_ order: ListOrder, kept: [String: Work] = [:]) -> SessionGroups {
            cache.groups(order: order, kept: kept) {
                builds += 1
                return SessionGroups(sessions, kept: kept, order: order)
            }
        }
        for _ in 0..<20 { _ = read(.state) }
        #expect(builds == 1)
        _ = read(.project)
        _ = read(.project, kept: ["s0": ready])
        cache.invalidate()
        _ = read(.project, kept: ["s0": ready])
        #expect(builds == 4)
    }

    private func work(_ state: String, _ why: String, order: Int = 0) throws -> Work { try Made.work(state, why, "\(why) line", ["order": order]) }

    @Test func whatNeedsAPersonComesFirst() throws {
        let groups = SessionGroups([
            try Made.session("done", work: work("done", "in_main", order: 40)),
            try Made.session("works", work: work("working", "writing", order: 30)),
            try Made.session("ready", work: work("ready", "checked", order: 20)),
            try Made.session("clash", work: work("needs_you", "clash", order: 12)),
            try Made.session("asks", work: work("needs_you", "approval", order: 10)),
        ])
        #expect(groups.groups.map(\.state) == [.needsYou, .ready, .working, .done])
        #expect(groups.groups.map(\.title) == [Copy.List.needsYou, Copy.List.ready, Copy.List.working, Copy.List.done])
        #expect(groups.all.map(\.id) == ["asks", "clash", "ready", "works", "done"])
        #expect(groups.waiting.map(\.id) == ["asks", "clash"])
    }

    @Test func oldHelpersKeepTheirThreeGroups() throws {
        let groups = SessionGroups([
            try Made.session("old", updated: "2026-12-24T12:00:00Z"), try Made.session("new", updated: "2026-12-25T12:00:00Z"),
            try Made.session("works", with: ["is_active": true, "active_state": "thinking"]), try Made.session("asks", with: ["has_pending_question": true]),
        ])
        #expect(groups.groups.map(\.title) == ["Needs you", "Working", "Earlier"])
        #expect(groups.all.map(\.id) == ["asks", "works", "new", "old"])
    }

    @Test func theSameOrderGoesByTheNewest() throws {
        let groups = SessionGroups([
            try Made.session("a", work: work("done", "answered"), updated: "2026-12-24T12:00:00Z"),
            try Made.session("b", work: work("done", "answered"), updated: "2026-12-25T12:00:00Z"),
        ])
        #expect(groups.all.map(\.id) == ["b", "a"])
    }

    @Test func onlyTheNewestFewOfWhatIsDone() throws {
        let sessions = try (0..<9).map { try Made.session("s\($0)", work: work("done", "answered", order: $0)) }
        let done = try #require(SessionGroups(sessions).groups.first)
        #expect(done.hidesSome)
        #expect(done.few().map(\.id) == ["s0", "s1", "s2", "s3", "s4"])
        // The open one is always there.
        #expect(done.few(with: "s7").map(\.id) == ["s0", "s1", "s2", "s3", "s4", "s7"])
        #expect(done.few(with: "s2").count == 5)
        #expect(done.few(with: "gone").count == 5)
        let few = try #require(SessionGroups(Array(sessions.prefix(5))).groups.first)
        #expect(!few.hidesSome && few.few().count == 5)
        let ready = try (0..<9).map { try Made.session("r\($0)", work: work("ready", "checked", order: $0)) }
        #expect(SessionGroups(ready).groups.first?.few().count == 9)
    }

    @Test func whatIsBeingReadStaysWhereItWas() throws {
        let read = try Made.session("read", work: work("done", "answered", order: 90))
        let other = try Made.session("other", work: work("ready", "answered", order: 50))
        let kept = ["read": try work("ready", "answered", order: 40)]
        #expect(SessionGroups([read, other], kept: kept)[.ready].map(\.id) == ["read", "other"])
        #expect(SessionGroups([read, other])[.done].map(\.id) == ["read"])
        // Something else has happened to it since, so it goes where it belongs.
        let landed = try Made.session("read", work: work("done", "in_main", order: 90))
        #expect(SessionGroups([landed, other], kept: kept)[.done].map(\.id) == ["read"])
    }

    @Test func theNextOneThatWaitsStartsOverAtTheEnd() throws {
        let groups = SessionGroups(try ["a", "b"].enumerated().map { try Made.session($1, work: work("needs_you", "question", order: $0)) })
        #expect(groups.nextWaiting(after: nil)?.id == "a")
        #expect(groups.nextWaiting(after: "a")?.id == "b")
        #expect(groups.nextWaiting(after: "b")?.id == "a")
        #expect(SessionGroups([]).nextWaiting(after: "a") == nil)
    }

    // MARK: The line under a title

    @Test func aReasonThenTheFolder() throws {
        let line = SessionLine(try Made.session(work: Made.work("checked")))
        #expect(line.reason == Made.work("checked").line)
        #expect(line.folder == "fieldnotes")
        #expect(line.plain == "\(Made.work("checked").line), fieldnotes")
    }

    @Test func whatIsOpenIsKnownBetterThanTheList() throws {
        let asks = try Made.session(work: Made.work("approval_command"), with: ["has_pending_approval": true])
        #expect(SessionLine(asks, approval: Made.command("rm -rf dist")).reason == Made.work("approval_command").line)
        // It asks for something else by now.
        #expect(SessionLine(asks, approval: Made.command("ls", id: "a2")).reason == ApprovalText(Made.command("ls")).line)
        let question = try Made.session(with: ["has_pending_question": true])
        #expect(SessionLine(question, question: Made.question("Which\none?")).reason == "Which one?")
        #expect(SessionLine(question).reason == Copy.List.asks)
        #expect(SessionLine(try Made.session(with: ["has_pending_approval": true])).reason == Copy.Row.waits)
    }

    @Test func withoutReasonsItReadsAsBefore() throws {
        #expect(SessionLine(try Made.session()).reason == "fieldnotes, done")
        #expect(SessionLine(try Made.session(with: ["message_count": 0])).reason == "fieldnotes, not started")
        #expect(SessionLine(try Made.session(with: ["is_active": true, "active_state": "thinking"])).reason == AgentState.thinking.workWords)
    }

    @Test func theMarkFollowsTheState() throws {
        #expect(try Made.session(work: Made.work("clash")).mark == .waiting)
        #expect(try Made.session(work: Made.work("checked")).mark == .ready)
        #expect(try Made.session(work: Made.work("writing")).mark == .working)
        #expect(try Made.session(work: Made.work("in_main")).mark == .arrived)
        #expect(try Made.session(work: Made.work("answered")).mark == .done)
        #expect(try Made.session(with: ["has_pending_approval": true]).mark == .waiting)
        #expect(try Made.session().mark == .done)
    }
}

struct RunningTimeTests {
    private let begun = "2026-12-25T11:58:00Z"

    @Test func aClockRunsWhileSomethingIsUnderWay() throws {
        let active: [String: Any] = ["is_active": true, "active_state": "thinking", "active_started_at": begun]
        #expect(try Made.session(work: Made.work("writing"), with: active).runsSince == TimestampFormatter.parse(begun))
        // From a helper that does not say what the work is.
        #expect(try Made.session(with: active).runsSince == TimestampFormatter.parse(begun))
        // Nobody writes any more, but the checks run, or the work goes into main.
        #expect(try Made.session(work: Made.work("checking")).runsSince == TimestampFormatter.parse("2026-12-25T17:40:02Z"))
        #expect(try Made.session(work: Made.work("landing")).runsSince == TimestampFormatter.parse("2026-12-25T17:40:02Z"))
    }

    @Test func noClockRunsWhileItWaitsOrIsDone() throws {
        let waits: [String: Any] = ["is_active": true, "active_state": "waiting_approval", "active_started_at": begun, "has_pending_approval": true]
        #expect(try Made.session(work: Made.work("approval_command"), with: waits).runsSince == nil)
        #expect(try Made.session(work: Made.work("checked")).runsSince == nil)
        #expect(try Made.session().runsSince == nil)
    }
}

struct BoxTests {
    @Test func theBoxOnlySpeaksOfWorkWhileThereIsSome() {
        let atRest = ChoiceWords.prompt(isWorking: false, isWaiting: false)
        #expect(ChoiceWords.prompt(isWorking: true, isWaiting: false) != atRest)
        // The answer is given above the box.
        #expect(ChoiceWords.prompt(isWorking: true, isWaiting: true) == atRest)
    }
}
