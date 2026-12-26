import AppKit
import Testing
@testable import HandsKit

/// The hands of the tests see nothing but the test app. Here is the proof.
@Suite(.onAFreeMac) struct RefusalTests {
    @Test(arguments: ["com.apple.finder", "com.apple.dock", "com.apple.Terminal", "com.apple.mail", "net.oovra.hypergravity.mac"])
    func anotherAppIsRefused(_ app: String) async throws {
        try await Trial.run { trial in
            for (what, given) in [
                ("allow", [:]), ("look", [:]), ("press", ["thing": 1]), ("write", ["text": "x"]), ("keys", ["keys": "a"]), ("picture", [:]),
                ("choose", ["path": ["File"]]), ("scroll", ["to": "down"]), ("open", [:]), ("wait_for", ["text": "x"]),
            ] as [(String, [String: Value])] {
                await refuses(.never, "\(what)") { try await trial.ask(what, given.merging(["app": .text(app)]) { $1 }) }
            }
        }
    }

    /// Before `watch` nobody could see what is done, or stop it.
    @Test func onlyLooksBeforeSomebodyWatches() async throws {
        try await Trial.run(isAllowed: false) { trial in
            try await trial.ask("allow")
            let form = try await trial.look(), thing: [String: Value] = ["thing": form.n("checkbox", "Paid")]
            for (what, given) in [("press", thing), ("keys", ["keys": "tab"]), ("scroll", [:]), ("open", [:])] as [(String, [String: Value])] {
                await refuses(.unclear, what) { try await trial.ask(what, given) }
            }
            try await trial.ask("watch")
            try await trial.step("press", thing)
            try await trial.ask("watch", ["on": false])
            await refuses(.unclear) { try await trial.step("press", thing) }
            #expect(try await trial.state()["form"]?["paid"] == 1)
        }
    }

    @Test func anAppThatIsTakenBackIsLeftAtOnce() async throws {
        try await Trial.run { trial in
            let start = ContinuousClock.now
            let waiting = Task { try await trial.ask("wait_for", ["text": "never there", "seconds": 20], as: StepAnswer.self) }
            try await Task.sleep(for: .milliseconds(300))
            try await trial.ask("forbid")
            await #expect(throws: Trouble.self) { try await waiting.value }
            #expect(ContinuousClock.now - start < .seconds(2))
        }
    }

    @Test func aPidIsNoWayIntoAnotherApp() async throws {
        try await Trial.run { trial in
            let finder = try #require(NSRunningApplication.runningApplications(withBundleIdentifier: "com.apple.finder").first?.processIdentifier)
            await refuses(.noApp) { try await trial.ask("look", ["pid": .number(Double(finder))]) }
        }
    }

    @Test func onlyTheTestAppIsListed() async throws {
        try await Trial.run { trial in
            for search in [nil, "a", "Mail", "com.apple.mail"] as [Value?] {
                let apps = try await trial.ask("apps", search.map { ["search": $0] } ?? [:], as: AppsAnswer.self).apps
                #expect(apps.allSatisfy { $0.id == Rules.testApp })
            }
            #expect(try await trial.ask("apps", ["search": .text(Rules.testApp)], as: AppsAnswer.self).apps.isEmpty == false)
        }
    }

    @Test func nothingWorksBeforeAYes() async throws {
        try await Trial.run(isAllowed: false) { trial in
            for what in ["look", "picture", "open"] { await refuses(.notAllowed, what) { try await trial.ask(what) } }
            await refuses(.notAllowed) { try await trial.step("press", ["thing": 1]) }
            try await trial.ask("allow", ["session": "somebody else"])
            await refuses(.notAllowed) { try await trial.ask("look") }
            try await trial.ask("allow")
            _ = try await trial.look()
            try await trial.ask("forbid")
            await refuses(.notAllowed) { try await trial.ask("look") }
        }
    }

    /// A yes is for the window as it was shown. What changes by itself all the time does not matter, what is in a field does.
    @Test func aYesHoldsOnlyForWhatWasShown() async throws {
        try await Trial.run { trial in
            let shown = try await trial.look()
            func send(_ mark: String) async throws { try await trial.step("press", ["thing": shown.n("button", "Send"), "expect": ["mark": .text(mark), "name": "Send"]]) }
            #expect(try await trial.step("press", ["thing": shown.n("button", "Slow")]).changed)
            #expect(try await trial.look().mark == shown.mark)
            try await trial.step("write", ["thing": shown.n("field", "Email"), "text": "somebody.else@example.com"])
            await refuses(.changed) { try await send(shown.mark) }
            #expect(await trial.happened("sent", within: 0.3) == nil)
            try await send(try await trial.look().mark)
            #expect(await trial.happened("sent")?["to"] == "somebody.else@example.com")
        }
    }

    /// One step ends, and the work goes on.
    @Test func whatNobodyWaitsForEndsAtOnce() async throws {
        try await Trial.run { trial in
            let start = ContinuousClock.now
            async let waiting: Void = refuses(.stopped) { try await trial.ask("wait_for", ["text": "never there", "seconds": 20]) }
            try await Task.sleep(for: .milliseconds(400))
            try trial.cancel()
            await waiting
            #expect(ContinuousClock.now - start < .seconds(2))
            #expect(try await trial.look().title == "Expenses")
        }
    }

    @Test func aQuestionThatMakesNoSenseIsAnswered() async throws {
        try await Trial.run { trial in
            await refuses(.unclear) { try await trial.ask("dance") }
            await refuses(.unclear) { try await trial.ask("press", ["thing": "the third"]) }
            await refuses(.unclear) { try await trial.step("press", [:]) }
            await refuses(.unclear) { try await trial.step("drag", ["at": [1, 2]]) }
            await refuses(.noWindow) { try await trial.step("press", ["window": 77, "thing": 1]) }
            await refuses(.unclear) { try await trial.step("scroll", ["to": "sideways"]) }
        }
    }

    /// A place is no way around the number of a thing, and a drag is no way around a press.
    @Test func placesAreNoWayAroundNames() async throws {
        try await Trial.run { trial in
            let form = try await trial.look()
            func middle(_ role: String, _ name: String) throws -> Value {
                let frame = try #require(form.thing(role, name)?.frame)
                return [.number(Double(frame[0] + frame[2] / 2)), .number(Double(frame[1] + frame[3] / 2))]
            }
            let send = try middle("button", "Send"), secret = try middle("password", "Password")
            await refuses(.unclear) { try await trial.step("press", ["at": send]) }
            await refuses(.unclear) { try await trial.step("drag", ["at": send, "to": send]) }
            await refuses(.unclear) { try await trial.step("drag", ["at": send, "to": [250, 400]]) }
            await refuses(.unclear) { try await trial.step("drag", ["thing": form.n("button", "Send"), "to": send]) }
            await refuses(.unclear) { try await trial.step("drag", ["thing": form.n("text", "Nothing saved"), "to": send]) }
            await refuses(.secret) { try await trial.step("press", ["at": secret]) }
            await refuses(.secret) { try await trial.step("drag", ["at": secret, "to": [250, 400]]) }
            // The button that closes the window. It has no number.
            await refuses(.unclear) { try await trial.step("press", ["at": [14, 14]]) }
            #expect(await trial.happened("sent", within: 0.3) == nil)
            #expect(try await trial.look().title == "Expenses")
        }
    }

    /// Writing is no way around the question of what Return would do.
    @Test func aNewLineIsNoWayAroundReturn() async throws {
        try await Trial.run { trial in
            let form = try await trial.look()
            await refuses(.unclear) { try await trial.step("write", ["thing": form.n("field", "Name"), "text": "Jane\n"]) }
            await refuses(.unclear) { try await trial.step("write", ["thing": form.n("field", "Name"), "text": "Jane\u{1b}"]) }
            let sheet = try #require(try await trial.step("press", ["thing": form.n("button", "Save")]).state)
            #expect(sheet.over == "sheet")
            await refuses(.unclear) { try await trial.step("write", ["text": "\n"]) }
            await refuses(.unclear) { try await trial.step("write", ["text": "x\r\n"]) }
            #expect(try await trial.step("write", ["text": "x", "how": "say"]).means?.what == "text")
            #expect(await trial.happened("saved", within: 0.3) == nil)
            try await trial.step("press", ["thing": sheet.n("button", "Cancel")])
            // In a text a new line is a new line.
            try await trial.step("press", ["thing": form.n("textarea", "Notes")])
            try await trial.step("write", ["text": "one\ntwo"])
            #expect(try await trial.state()["form"]?["notes"] == "one\ntwo")
        }
    }
}
