import AppKit
import Testing
@testable import HandsKit

@Suite(.onAFreeMac) struct WindowTests {
    @Test func aQuestionInAWindowOfItsOwnComesFirst() async throws {
        try await Trial.run { trial in
            let form = try await trial.look()
            let asked = try #require(try await trial.step("press", ["thing": form.n("button", "Reset")]).state)
            #expect(asked.window != 1)
            #expect(asked.thing("text", "Reset everything?") != nil)
            #expect(try await trial.look().window == asked.window)
            let after = try await trial.step("press", ["window": .number(Double(asked.window)), "thing": asked.n("button", "Cancel")])
            #expect(after.notes.contains(.windowClosed))
            #expect(after.state?.window == 1)
            #expect(await trial.happened("said") == ["did": "said", "what": "Not reset"])
        }
    }

    @Test func worksInASecondWindowAndLeavesTheFirstInUse() async throws {
        try await Trial.run { trial in
            let form = try await trial.look()
            let step = try await trial.step("choose", ["path": ["View", "Show Details"]])
            #expect(step.state?.others.map(\.title) == ["Details"])
            let details = try await trial.look(2)
            #expect(details.file == "/tmp/Details of a trip.txt")
            #expect(Set(details.things.map(\.n)).isDisjoint(with: form.things.map(\.n)))
            try await trial.step("write", ["window": 2, "thing": details.n("field", "Project"), "text": "Barn"])
            #expect(try await trial.look(2).thing("field", "Project")?.value == "Barn")
            let closed = try await trial.step("press", ["window": 2, "thing": details.n("button", "Close Details")])
            #expect(closed.notes.contains(.windowClosed))
            await refuses(.noWindow) { _ = try await trial.look(2) }
        }
    }

    @Test(arguments: [("minimise", "minimised"), ("hide", "hidden"), ("elsewhere", "elsewhere"), ("cover", nil)])
    func worksInAWindowNobodySees(_ how: String, _ state: String?) async throws {
        try await Trial.run { trial in
            let form = try await trial.look()
            try await trial.tell(how)
            if how == "elsewhere", await trial.app.lines.first(within: 1, where: { $0["did"] == "only one space" }) != nil { return }
            // The way into the Dock takes a moment.
            for _ in 0..<40 where state != nil {
                if try await trial.look().states == [state ?? ""] { break }
                try await Task.sleep(for: .milliseconds(100))
            }
            #expect(try await trial.look().states == [state].compactMap { $0 })
            try await trial.step("write", ["thing": form.n("field", "Name"), "text": "Jane"])
            try await trial.step("press", ["thing": form.n("checkbox", "Paid")])
            try await trial.step("keys", ["keys": "cmd+shift+e"])
            #expect(await trial.happened("menu") == ["did": "menu", "what": "Table (CSV)…"])
            #expect(try await trial.ask("picture", ["window": 1], as: PictureAnswer.self).size[0] > 400)
            let known = try await trial.state()["form"]
            #expect(known?["name"] == "Jane")
            #expect(known?["paid"] == 1)
            // It is as hidden as before.
            #expect(try await trial.look().states == [state].compactMap { $0 })
        }
    }

    /// A second copy of the test app stands for the app that the person works in.
    @Test func aWindowThatCameUpGoesBackBehindTheOneOfThePerson() async throws {
        try await Trial.run("--raise-on-press", tab: "Board") { trial in
            let other = try Program(Built.testApp, ["--corner", "\(trial.corner + 4)"])
            _ = await other.lines.first { $0["did"] == "ready" }
            Element.app(other.pid).elements(kAXWindowsAttribute).first?.perform(kAXRaiseAction)
            trial.person.does { $0.front = other.pid }
            func order() -> [pid_t] { trial.person.windows.map(\.pid).filter { [trial.app.pid, other.pid].contains($0) } }
            for _ in 0..<50 where order().first != other.pid { try await Task.sleep(for: .milliseconds(20)) }
            #expect(order().first == other.pid)
            // A place in our window that the other one does not cover.
            let step = try await trial.step("press", ["at": [142, 205]])
            #expect(step.notes.contains(.raised))
            #expect(await trial.happened("square") != nil)
            for _ in 0..<50 where order().first != other.pid { try await Task.sleep(for: .milliseconds(20)) }
            #expect(order().first == other.pid)
            await other.end()
        }
    }
}
