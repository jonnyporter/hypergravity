import AppKit
import Testing
@testable import HandsKit

@Suite(.onAFreeMac) struct MenuTests {
    @Test func choosesFromTheMenuBarWithoutOpeningIt() async throws {
        try await Trial.run { trial in
            let menus = try await trial.step("choose", ["path": []]).choices
            // The menu of macOS itself is left out.
            #expect(menus?.map(\.title) == ["Hands Test", "File", "Edit", "View"])
            let file = try await trial.step("choose", ["path": ["File"]]).choices
            #expect(file?.first == Choice(title: "New", keys: "cmd+n", states: []))
            #expect(file?.first { $0.title == "Export" }?.states == ["more"])

            let step = try await trial.step("choose", ["path": ["File", "Export", "PDF"]])
            #expect(step.means == Meaning(what: "menu", name: "PDF…", path: ["File", "Export", "PDF…"]))
            #expect(await trial.happened("menu") == ["did": "menu", "what": "PDF…"])
            await refuses(.unclear) { try await trial.step("choose", ["path": ["File", "Nonsense"]]) }
            await refuses(.unclear) { try await trial.step("choose", ["path": ["Apple", "Sleep"]]) }
        }
    }

    @Test func aCommandThatIsSwitchedOffDoesNothing() async throws {
        try await Trial.run { trial in
            await refuses(.notPossible) { try await trial.step("choose", ["path": ["View", "Never Possible"]]) }
            // Switched off on this page, and possible on the other one.
            await refuses(.notPossible) { try await trial.step("choose", ["path": ["View", "Only With a Table"]]) }
            #expect(await trial.happened("menu", within: 0.3) == nil)
            try await trial.open(tab: "Table")
            try await trial.step("choose", ["path": ["View", "Only With a Table"]])
            #expect(await trial.happened("menu") == ["did": "menu", "what": "Only With a Table"])
        }
    }

    @Test func commandKeysReachAnAppThatIsNotInFront() async throws {
        try await Trial.run { trial in
            let step = try await trial.step("keys", ["keys": "cmd+shift+e"])
            #expect(step.means == Meaning(what: "menu", name: "Table (CSV)…", path: ["File", "Export", "Table (CSV)…"]))
            #expect(await trial.happened("menu") == ["did": "menu", "what": "Table (CSV)…"])
        }
    }

    /// Commands that work on what is selected are switched off as long as the app is not in use.
    @Test(arguments: [true, false]) func commandsForTheTextInUseWork(isReadBefore: Bool) async throws {
        try await Trial.run { trial in
            let form = try await trial.look()
            try await trial.step("write", ["thing": form.n("textarea", "Notes"), "text": "hello"])
            #expect(try await trial.step("keys", ["keys": "cmd+a"]).notes.isEmpty)
            if isReadBefore {
                let edit = try await trial.step("choose", ["path": ["Edit"]]).choices
                #expect(edit?.first { $0.title == "Make Upper Case" }?.states == [])
            }
            try await trial.step("choose", ["path": ["Edit", "Make Upper Case"]])
            let known = try await trial.state()["form"]
            #expect(known?["notes"] == "HELLO")
        }
    }

    @Test func theClipboardBelongsToThePerson() async throws {
        try await Trial.run { trial in
            for keys in ["cmd+c", "cmd+v", "cmd+x"] {
                await refuses(.notAllowed) { try await trial.step("keys", ["keys": .text(keys)]) }
            }
            await refuses(.notAllowed) { try await trial.step("choose", ["path": ["Edit", "Copy"]]) }
            let meaning = try await trial.step("keys", ["keys": "cmd+c", "how": "say"]).means
            #expect(meaning?.clipboard == true)
            // By its name, when it has no keys.
            await refuses(.notAllowed) { try await trial.step("choose", ["path": ["Edit", "Copy as Text"]]) }
        }
    }

    /// The menu of a text shows no keys beside its commands.
    @Test func theClipboardBelongsToThePersonInEveryMenu() async throws {
        try await Trial.run { trial in
            let form = try await trial.look(), field = form.n("textarea", "Notes"), count = NSPasteboard.general.changeCount
            // Without a selection these commands are switched off.
            try await trial.step("write", ["thing": field, "text": "hello"])
            try await trial.step("keys", ["keys": "cmd+a"])
            let titles = try await trial.step("choose", ["thing": field]).choices?.map(\.title) ?? []
            #expect(titles.contains("Copy"))
            #expect(!titles.contains("Services"))
            for option in ["Copy", "Cut"] {
                await refuses(.notAllowed) { try await trial.step("choose", ["thing": field, "option": .text(option)]) }
                #expect(try await trial.step("choose", ["thing": field, "option": .text(option), "how": "say"]).means?.clipboard == true)
            }
            // Only the whole name counts.
            await refuses(.unclear) { try await trial.step("choose", ["thing": field, "option": "Cop"]) }
            #expect(NSPasteboard.general.changeCount == count)
            #expect(try await trial.state()["form"]?["notes"] == "hello")
        }
    }

    /// Menus write these keys as signs.
    @Test func knowsCommandsWithKeysThatHaveNoLetter() async throws {
        try await Trial.run { trial in
            for (keys, path) in [("cmd+return", ["File", "Send"]), ("cmd+delete", ["Edit", "Remove Everything"]), ("f5", ["View", "Start Over"]), ("cmd+shift+c", ["View", "Show Colors"])] {
                // Twice: the second time it knows where to look.
                for _ in 0..<2 {
                    #expect(try await trial.step("keys", ["keys": .text(keys), "how": "say"]).means == Meaning(what: "menu", name: path[1], path: path))
                }
            }
            #expect(await trial.happened("menu", within: 0.3) == nil)
            try await trial.step("keys", ["keys": "f5"])
            #expect(await trial.happened("menu") == ["did": "menu", "what": "Start Over"])
        }
    }

    @Test func keysThatDecideComeAlone() async throws {
        try await Trial.run(tab: "Table") { trial in
            for keys in ["down down return", "cmd+a delete", "down f5", "down d", "tab space"] {
                await refuses(.unclear) { try await trial.step("keys", ["keys": .text(keys)]) }
            }
            try await trial.step("keys", ["keys": "down down"])
            #expect(await trial.happened("selected") == ["did": "selected", "row": 0])
            #expect(await trial.happened("selected") == ["did": "selected", "row": 1])
        }
    }

    @Test func saysWhatReturnWouldDo() async throws {
        try await Trial.run { trial in
            let form = try await trial.look()
            #expect(try await trial.step("keys", ["keys": "return", "thing": form.n("textarea", "Notes"), "how": "say"]).means?.what == "text")
            #expect(try await trial.step("keys", ["keys": "return", "thing": form.n("field", "Name"), "how": "say"]).means == Meaning(what: "unknown", thing: form.thing("field", "Name")?.n, name: "Name"))
            let alert = try #require(try await trial.step("press", ["thing": form.n("button", "Delete")]).state)
            #expect(alert.over == "alert")
            #expect(try await trial.step("keys", ["keys": "return", "how": "say"]).means?.name == "Delete")
            #expect(await trial.happened("said", within: 0.2) == nil)
            try await trial.step("press", ["thing": alert.n("button", "Keep")])
            #expect(await trial.happened("said") == ["did": "said", "what": "Kept"])
        }
    }
}
