import AppKit
import Testing
@testable import HandsKit

/// What goes wrong easily in real apps.
@Suite(.onAFreeMac) struct OddTests {
    private static let secrets = ["sk-live-999", "open-text-77", "plain-hunter", "hebrew-hunter"]

    /// Nothing marks these as secret but the words beside them, on the left or on the right.
    @Test func hidesWhatStandsBesideTheWordPassword() async throws {
        try await Trial.run(tab: "Odd") { trial in
            let odd = try await trial.look()
            let text = String(decoding: try JSONEncoder().encode(odd), as: UTF8.self)
            for secret in Self.secrets { #expect(!text.contains(secret), "\(secret)") }
            #expect(odd.things.filter(\.isSecret).map(\.name).sorted() == ["API key", "Password", "Password", "סיסמה"])
            // Other fields get their names from there too.
            #expect(odd.thing("field", "الاسم")?.value == "Jane")
            #expect(odd.thing("text", "R-2041") != nil)
            // Many small questions don't spell it out either.
            for part in ["sk-live", "open-text", "plain", "hebrew"] {
                #expect(try await trial.ask("look", ["window": 1, "search": .text(part)], as: FoundAnswer.self).things.isEmpty, "\(part)")
            }
            // Not in a picture, and not when a sheet lies over the window.
            #expect(try await trial.ask("picture", ["window": 1], as: PictureAnswer.self).hidden == 4)
            try await trial.tell("sheet")
            for _ in 0..<50 where try await trial.look().over == nil { try await Task.sleep(for: .milliseconds(20)) }
            #expect(try await trial.ask("picture", ["window": 1], as: PictureAnswer.self).hidden == 4)
        }
    }

    /// In apps for messages Return sends, so a new line in a text is written in another way.
    @Test func aNewLineSendsNothing() async throws {
        try await Trial.run(tab: "Odd") { trial in
            let message: [String: Value] = ["thing": try await trial.look().n("textarea", "Message")]
            #expect(try await trial.step("write", message.merging(["text": "Dear Jane,\n\tsee you"]) { $1 }).how == "keys")
            // Also into the field that is in use, without its number.
            let step = try await trial.step("write", ["text": "\nJohn"])
            #expect(step.state?.thing("textarea", "Message")?.value == "Dear Jane,\n\tsee you\nJohn")
            #expect(await trial.happened("message", within: 0.3) == nil)
            try await trial.step("keys", message.merging(["keys": "return"]) { $1 })
            #expect(await trial.happened("message")?["text"] == "Dear Jane,\n\tsee you\nJohn")
        }
    }

    /// A clock ticks ten times a second in this window.
    @Test func aClockIsNoAnswerToAStep() async throws {
        try await Trial.run(tab: "Odd") { trial in
            let odd = try await trial.look(), confirm: [String: Value] = ["thing": odd.n("button", "Confirm")]
            try await trial.step("press", confirm)
            for _ in 0..<2 { #expect(try await trial.step("press", confirm).changed == false) }
            #expect(try await trial.look().mark == trial.look().mark)
            // And what really changes is seen at once.
            let start = ContinuousClock.now
            #expect(try await trial.step("press", ["thing": odd.n("tab", "Board")]).changed)
            #expect(ContinuousClock.now - start < .seconds(1.2))
        }
    }

    @Test func aYesForAnAmountHoldsForNoOther() async throws {
        try await Trial.run(tab: "Odd") { trial in
            let picture = try await trial.ask("picture", ["window": 1], as: PictureAnswer.self)
            let odd = try await trial.look()
            #expect(picture.mark == odd.mark)
            try await trial.tell("total", "Total: $10,000.00")
            _ = await trial.happened("total")
            await refuses(.changed) { try await trial.step("press", ["thing": odd.n("button", "Confirm"), "expect": ["mark": .text(picture.mark)]]) }
            #expect(await trial.happened("confirmed", within: 0.3) == nil)
            try await trial.step("press", ["thing": odd.n("button", "Confirm"), "expect": ["mark": .text(try await trial.look().mark)]])
            #expect(await trial.happened("confirmed")?["total"] == "Total: $10,000.00")
        }
    }

    /// It closes with any click beside it.
    @Test func keysLeaveAPopoverOpen() async throws {
        try await Trial.run(tab: "Odd") { trial in
            let odd = try await trial.look()
            let over = try #require(try await trial.step("press", ["thing": odd.n("button", "Add a comment")]).state)
            let field = try #require(over.thing("field", "Comment"))
            #expect(field.section == "Popover")
            try await trial.step("press", ["thing": .number(Double(field.n))])
            try await trial.step("write", ["text": "by keys"])
            #expect(try await trial.state()["odd"]?["comment"] == "by keys")
            let closed = await trial.happened("popover closed", within: 0.1)
            #expect(try await trial.state()["odd"]?["popover"] == 1, "\(String(describing: closed))")
            // As long as it is open the app believes that it is in use.
            #expect(try await trial.state()["active"] == 1)
            try await trial.step("press", ["thing": over.n("button", "Add")])
            #expect(await trial.happened("comment")?["text"] == "by keys")
            try await trial.step("keys", ["keys": "escape"])
            #expect(await trial.happened("popover closed") != nil)
            #expect(try await trial.state()["active"] == 0)
        }
    }

    /// The address of a browser goes back to where it was when somebody leaves it.
    @Test func anAddressGoesWhereReturnSendsIt() async throws {
        try await Trial.run(tab: "Odd") { trial in
            let odd = try await trial.look()
            let step = try await trial.step("write", ["thing": odd.n("field", "Address"), "text": "next.example.com"])
            #expect(step.notes.isEmpty)
            try await trial.step("keys", ["thing": odd.n("field", "Address"), "keys": "return"])
            #expect(await trial.happened("went")?["to"] == "next.example.com")
        }
    }

    /// Some apps say what is in them only when they are asked by a certain name.
    @Test func asksAgainThoseWhoSayNothing() async throws {
        try await Trial.run(tab: "Odd") { trial in
            #expect(try await trial.look().thing("button", "Hidden at first") != nil)
            #expect(await trial.happened("asked for more") == ["did": "asked for more", "on": 1])
            try await trial.ask("watch", ["on": false])
            #expect(await trial.happened("asked for more") == ["did": "asked for more", "on": 0])
        }
    }

    @Test func readsAVeryLongTable() async throws {
        try await Trial.run("--rows", "20000", tab: "Table") { trial in
            let start = ContinuousClock.now, table = try await trial.look()
            #expect(ContinuousClock.now - start < .seconds(1))
            #expect(table.thing("table")?.value?.hasSuffix(" of 20000") == true)
            #expect(table.thing("row", "R-1002") != nil)
            #expect(try await trial.ask("picture", ["window": 1], as: PictureAnswer.self).hidden == 0)
        }
    }
}
