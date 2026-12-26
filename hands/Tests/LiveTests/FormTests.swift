import Foundation
import Testing
@testable import HandsKit

@Suite(.onAFreeMac) struct FormTests {
    @Test func fillsInAndSavesAForm() async throws {
        try await Trial.run { trial in
            let form = try await trial.look()
            #expect(form.title == "Expenses")
            for (role, name, text) in [("field", "Name", "Jane Miller"), ("field", "Email", "jane@example.com"), ("field", "Amount", "125.50"), ("textarea", "Notes", "First line\nSecond line")] {
                let step = try await trial.step("write", ["thing": form.n(role, name), "text": .text(text)])
                #expect(step.state?.thing(role, name)?.value == text)
                #expect(step.notes.isEmpty)
            }
            try await trial.step("press", ["thing": form.n("checkbox", "Paid")])
            try await trial.step("press", ["thing": form.n("radio", "Monthly")])
            try await trial.step("write", ["thing": form.n("slider", "Priority"), "text": "7"])
            try await trial.step("write", ["thing": form.n("stepper", "Copies"), "text": "2"])
            let known = try await trial.state()["form"]
            for (name, value) in ["name": "Jane Miller", "notes": "First line\nSecond line", "paid": 1, "monthly": 1, "priority": 7, "copies": 2] as [String: Value] {
                #expect(known?[name] == value)
            }

            let sheet = try #require(try await trial.step("press", ["thing": form.n("button", "Save")]).state)
            #expect(sheet.over == "sheet")
            // Only what is in the sheet can be used now.
            #expect(sheet.things.map(\.role) == ["field", "button", "button"])
            try await trial.step("write", ["thing": sheet.n("field", "Save as"), "text": "December"])
            let meaning = try await trial.step("keys", ["keys": "return", "how": "say"]).means
            #expect(meaning == Meaning(what: "button", thing: sheet.default, name: "Save"))
            let after = try await trial.step("keys", ["keys": "return"])
            #expect(after.state?.over == nil)
            #expect(after.state?.thing("text", "Saved as December") != nil)
            // The things behind the sheet still have the numbers they had.
            #expect(after.state?.n("button", "Send") == form.n("button", "Send"))
            #expect(await trial.happened("saved") == ["did": "saved", "as": "December", "Name": "Jane Miller", "Email": "jane@example.com", "Amount": "125.50"])
        }
    }

    @Test func choosesWithoutLiftingTheWindow() async throws {
        try await Trial.run { trial in
            let form = try await trial.look()
            for (role, name, option) in [("popup", "Category", "Tools"), ("combobox", "City", "Lisbon")] {
                let step = try await trial.step("choose", ["thing": form.n(role, name), "option": .text(option)])
                #expect(step.state?.thing(role, name)?.value == option)
                #expect(step.notes.isEmpty)
            }
            let known = try await trial.state()["form"]
            #expect(known?["category"] == "Tools")
            #expect(known?["city"] == "Lisbon")
            await refuses(.unclear) { try await trial.step("choose", ["thing": form.n("popup", "Category"), "option": "Nonsense"]) }
            #expect(try await trial.state()["form"]?["category"] == "Tools")
            // The letters lead to Food, but nobody asked for that.
            await refuses(.unclear) { try await trial.step("choose", ["thing": form.n("popup", "Category"), "option": "Foo"]) }
            #expect(try await trial.state()["form"]?["category"] == "Tools")
        }
    }

    @Test func neverReadsOrWritesAPassword() async throws {
        try await Trial.run { trial in
            let form = try await trial.look()
            let secret = try #require(form.thing("password", "Password"))
            #expect(secret.isSecret)
            #expect(secret.value == nil)
            #expect(secret.length == nil)
            let thing = form.n("password")
            for (what, given) in [
                ("write", ["thing": thing, "text": "x"]), ("press", ["thing": thing]), ("look", ["thing": thing]),
                ("keys", ["thing": thing, "keys": "a"]), ("drag", ["thing": thing, "to": [10, 10]]),
            ] as [(String, [String: Value])] {
                await refuses(.secret, "\(what)") { try await trial.ask(what, given) }
            }
            // Nothing that the hands ever said has it.
            #expect(!String(decoding: try JSONEncoder().encode(form), as: UTF8.self).contains("hunter2"))
            #expect(try await trial.state()["form"]?["secret"] == "hunter2")
        }
    }

    @Test func saysWhenTheAppTakesATextBack() async throws {
        try await Trial.run { trial in
            let form = try await trial.look()
            let step = try await trial.step("write", ["thing": form.n("field", "Amount"), "text": "abc"])
            #expect(step.notes == [.changedByApp])
            #expect(step.state?.thing("field", "Amount")?.value == "0")
        }
    }

    @Test func saysWhatHappenedAndWhatDidNot() async throws {
        try await Trial.run { trial in
            let form = try await trial.look()
            #expect(try await trial.step("press", ["thing": form.n("button", "Does nothing")]).changed == false)
            await refuses(.notPossible) { try await trial.step("press", ["thing": form.n("button", "Pay")]) }
            // Something that takes half a second is waited for, something longer only when asked.
            let slow = try await trial.step("press", ["thing": form.n("button", "Slow")])
            #expect(slow.state?.thing("text", "Slow is done") != nil)
            #expect(try await trial.step("press", ["thing": form.n("button", "Load")]).changed == false)
            let loaded = try await trial.step("wait_for", ["text": "loaded 12", "seconds": 5])
            #expect(loaded.state?.thing("text", "Loaded 12 rows") != nil)
            #expect(loaded.notes.isEmpty)
            #expect(try await trial.step("wait_for", ["text": "loaded 12", "gone": true, "seconds": 0.5]).notes == [.timeOver])
        }
    }

    @Test func doesNothingWhenTheThingIsAnother() async throws {
        try await Trial.run { trial in
            let form = try await trial.look()
            await refuses(.changed) { try await trial.step("press", ["thing": form.n("button", "Send"), "expect": ["role": "button", "name": "Save…"]]) }
            await refuses(.gone) { try await trial.step("press", ["thing": 999]) }
            // On another page it is out of sight, also for the person.
            try await trial.open(tab: "Table")
            await refuses(.gone) { try await trial.step("press", ["thing": form.n("button", "Send")]) }
            #expect(await trial.happened("sent", within: 0.3) == nil)
        }
    }

    @Test func writesMoreAndTypesWhereTheCursorIs() async throws {
        try await Trial.run { trial in
            let form = try await trial.look()
            try await trial.step("write", ["thing": form.n("textarea", "Notes"), "text": "one"])
            try await trial.step("write", ["thing": form.n("textarea", "Notes"), "text": " two", "how": "append"])
            let typed = try await trial.step("write", ["text": " three"])
            #expect(typed.how == "keys")
            #expect(try await trial.state()["form"]?["notes"] == "one two three")
            let whole = try await trial.ask("look", ["window": 1, "thing": form.n("textarea", "Notes")], as: TextAnswer.self)
            #expect(whole.text == "one two three")
        }
    }
}
