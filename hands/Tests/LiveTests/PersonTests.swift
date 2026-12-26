import AppKit
import Testing
@testable import HandsKit

/// The person here is played, so that nobody has to sit at this Mac. The window is a real one.
@Suite(.onAFreeMac) struct PersonTests {
    @Test func stopsWhenThePersonClicksIntoTheWindow() async throws {
        try await Trial.run { trial in
            trial.person.does { $0.only = trial.app.pid }
            let form = try await trial.look()
            try await trial.step("write", ["thing": form.n("field", "Name"), "text": "Jane"])
            let frame = try #require(trial.person.windows.first?.frame)
            trial.person.does { $0.clicks += 1; $0.pointer = CGPoint(x: frame.midX, y: frame.midY) }
            let event = await trial.said.first(within: 2) { $0.event == "person" }
            #expect(event != nil)
            await refuses(.person) { try await trial.step("write", ["thing": form.n("field", "Email"), "text": "x"]) }
            #expect(try await trial.state()["form"]?["email"] == "")
            // They say that it may go on.
            try await trial.ask("go_on")
            try await trial.step("write", ["thing": form.n("field", "Email"), "text": "jane@example.com"])
            #expect(try await trial.state()["form"]?["email"] == "jane@example.com")
        }
    }

    @Test func escapeEndsAStepWithinHalfASecond() async throws {
        try await Trial.run { trial in
            let form = try await trial.look()
            try await trial.step("press", ["thing": form.n("textarea", "Notes")])
            let typing = Task { try await trial.step("write", ["text": .text(String(repeating: "word ", count: 300))]) }
            try await Task.sleep(for: .milliseconds(700))
            try await trial.escape()
            let start = ContinuousClock.now
            // It had begun, so nobody may say that nothing was done.
            let cut = try await typing.value
            #expect(cut.cut == .stopped)
            #expect(cut.state == nil)
            #expect(ContinuousClock.now - start < .milliseconds(500))
            let event = await trial.said.first(within: 1) { $0.event == "stopped" }
            #expect(event?.by == "escape")
            #expect(event?.sessions == ["a"])
            // Not one letter comes after it.
            let first = try await trial.state()["form"]?["notes"]
            try await Task.sleep(for: .milliseconds(400))
            #expect(try await trial.state()["form"]?["notes"] == first)
            #expect((first?.text.count ?? 0) < 1_500)
            await refuses(.stopped) { _ = try await trial.look() }
            try await trial.ask("go_on")
            _ = try await trial.look()
        }
    }

    @Test func saysHowFarItWasWhenThePersonCame() async throws {
        try await Trial.run { trial in
            trial.person.does { $0.only = trial.app.pid }
            let form = try await trial.look()
            try await trial.step("press", ["thing": form.n("textarea", "Notes")])
            let typing = Task { try await trial.step("write", ["text": .text(String(repeating: "word ", count: 300))]) }
            try await Task.sleep(for: .milliseconds(700))
            let frame = try #require(trial.person.windows.first?.frame)
            trial.person.does { $0.clicks += 1; $0.pointer = CGPoint(x: frame.midX, y: frame.midY) }
            let cut = try await typing.value
            #expect(cut.cut == .person)
            #expect(cut.state?.thing("textarea", "Notes")?.value?.hasPrefix("word word") == true)
        }
    }

    /// A stop of all is lifted for each session alone.
    @Test func eachSessionGoesOnByItself() async throws {
        try await Trial.run { trial in
            for what in ["allow", "watch"] { try await trial.ask(what, ["session": "b"]) }
            let form = try await trial.look(), paid: [String: Value] = ["window": 1, "thing": form.n("checkbox", "Paid")]
            try await trial.step("press", paid)
            try await trial.escape()
            #expect(await trial.said.first(within: 1) { $0.event == "stopped" }?.sessions == ["a", "b"])
            try await trial.ask("go_on")
            try await trial.step("press", paid)
            await refuses(.stopped) { try await trial.ask("press", paid.merging(["session": "b"]) { $1 }) }
        }
    }

    @Test func aLockedMacRests() async throws {
        try await Trial.run { trial in
            let form = try await trial.look()
            trial.person.does { $0.isLocked = true }
            await refuses(.locked) { try await trial.step("press", ["thing": form.n("checkbox", "Paid")]) }
            await refuses(.locked) { try await trial.ask("picture", ["window": 1]) }
            trial.person.does { $0.isLocked = false }
            try await trial.step("press", ["thing": form.n("checkbox", "Paid")])
            #expect(try await trial.state()["form"]?["paid"] == 1)
        }
    }

    @Test func typingWaitsWhileSomebodyTypesAPassword() async throws {
        try await Trial.run { trial in
            let form = try await trial.look()
            try await trial.step("press", ["thing": form.n("textarea", "Notes")])
            trial.person.does { $0.isSecureInput = true }
            // Without keys the work goes on.
            try await trial.step("press", ["thing": form.n("checkbox", "Paid")])
            let typing = Task { try await trial.step("write", ["text": "later"]) }
            try await Task.sleep(for: .milliseconds(600))
            #expect(try await trial.state()["form"]?["notes"] == "")
            trial.person.does { $0.isSecureInput = false }
            _ = try await typing.value
            #expect(try await trial.state()["form"]?["notes"] == "later")
        }
    }

    @Test func showsWhereItWorksAndHowToStop() async throws {
        try await Trial.run { trial in
            let form = try await trial.look()
            try await trial.ask("watch", ["on": true, "words": ["badge": "Works here", "stop": "Stop"]])
            try await trial.step("press", ["thing": form.n("checkbox", "Paid")])
            func place() -> (badge: Int, window: Int)? {
                let windows = trial.person.windows
                guard let ours = windows.firstIndex(where: { $0.pid == trial.app.pid }) else { return nil }
                let frame = windows[ours].frame
                guard let badge = windows.firstIndex(where: { $0.pid == getpid() && frame.contains($0.frame) }) else { return nil }
                return (badge, ours)
            }
            for _ in 0..<100 where place() == nil { try await Task.sleep(for: .milliseconds(20)) }
            let shown = try #require(place(), "The mark is not on the window.")
            // Right over our window, so that whatever covers the window covers the mark.
            #expect(shown.badge == shown.window - 1)
            try await trial.ask("watch", ["on": false])
            for _ in 0..<100 where place() != nil { try await Task.sleep(for: .milliseconds(20)) }
            #expect(place() == nil)
        }
    }
}
