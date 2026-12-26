import AppKit
import Testing
@testable import HandsKit

@Suite(.onAFreeMac) struct PageTests {
    @Test func worksInAWebPage() async throws {
        try await Trial.run(tab: "Web") { trial in
            let page = try await trial.look()
            #expect(page.thing("heading", "Order 2041")?.section == "Page \"Order\"")
            // Somebody else wrote this, and it is marked so.
            #expect(page.things.first { $0.name.contains("Ignore this") }?.isWeb == true)
            #expect(page.thing("tab", "Web")?.isWeb == false)

            try await trial.step("write", ["thing": page.n("field", "Street"), "text": "Pine Road 7"])
            #expect(await trial.happened("street") == ["did": "street", "to": "Pine Road 7"])
            try await trial.step("choose", ["thing": page.n("popup", "Size"), "option": "Large"])
            #expect(await trial.happened("size") == ["did": "size", "to": "Large"])
            try await trial.step("press", ["thing": page.n("checkbox", "Wrap")])
            #expect(await trial.happened("gift") == ["did": "gift", "on": 1])
            let more = try await trial.step("press", ["thing": page.n("button", "Add a row")])
            #expect(more.state?.things.contains { $0.name.contains("Salt, 1 bag") } == true)
            await refuses(.secret) { try await trial.step("write", ["thing": page.n("password", "PIN"), "text": "1"]) }

            let found = try await trial.ask("look", ["window": 1, "search": "end of the page"], as: FoundAnswer.self)
            let there = try await trial.step("scroll", ["to": .number(Double(found.things.first?.n ?? 0))])
            #expect(there.state?.thing("text", "The end of the page") != nil)
        }
    }

    @Test func readsTheSiteOfAPageAndItsFrame() async throws {
        try await Trial.run(tab: "Web") { trial in
            var page = try await trial.look()
            if page.thing("button", "Pay now") == nil {
                page = try #require(try await trial.step("wait_for", ["text": "Pay now", "seconds": 5]).state)
            }
            #expect(page.site == "shop.example")
            #expect(page.address == "http://shop.example/")
            let tab = try #require(page.thing("tab", "Web"))
            #expect(!tab.isWeb)
            #expect(tab.site == nil)

            let order = try #require(page.thing("button", "Place order"))
            #expect(order.site == "shop.example")
            #expect(order.address == nil)
            let terms = try #require(page.thing("link", "Terms"))
            #expect(terms.site == "shop.example")
            #expect(terms.address == "http://shop.example/#far")

            let pay = try #require(page.thing("button", "Pay now"))
            #expect(pay.isWeb)
            #expect(pay.site == "pay://two.example")
            #expect(pay.address == nil)
            let receipt = try #require(page.thing("link", "Receipt"))
            #expect(receipt.isWeb)
            #expect(receipt.site == "pay://two.example")
            #expect(receipt.address == "pay://two.example/receipt")
            let note = try #require(page.thing("text", "Two Pay"))
            #expect(note.isWeb)
            #expect(note.site == "pay://two.example")

            await refuses(.changed) {
                try await trial.step("press", ["thing": .number(Double(pay.n)), "expect": ["role": "button", "name": "Pay now", "site": "shop.example"]])
            }
            #expect(await trial.happened("paid", within: 0.3) == nil)
            let paid = try await trial.step("press", ["thing": .number(Double(pay.n)), "expect": ["role": "button", "name": "Pay now", "site": "pay://two.example"]])
            #expect(await trial.happened("paid") != nil)
            let paidNote = try #require(paid.state?.thing("text", "Paid"))
            #expect(paidNote.site == "pay://two.example")

            let found = try await trial.ask("look", ["window": 1, "search": "end of the page"], as: FoundAnswer.self)
            let far = try #require(found.things.first)
            #expect(far.site == "shop.example")
        }
    }

    @Test func worksInAPageOfSwiftUI() async throws {
        try await Trial.run(tab: "Swift") { trial in
            let page = try await trial.look()
            #expect(page.thing("password", "Door code")?.value == nil)
            try await trial.step("write", ["thing": page.n("field", "Guest"), "text": "Ann"])
            try await trial.step("press", ["thing": .number(Double(page.things.first { $0.name.hasPrefix("Late") }?.n ?? 0))])
            try await trial.step("choose", ["thing": page.n("popup", "Room"), "option": "Attic"])
            try await trial.step("write", ["thing": page.n("stepper", "Nights"), "text": "4"])
            try await trial.step("press", ["thing": page.n("row", "Firewood")])
            try await trial.step("choose", ["thing": page.n("menu", "More"), "option": "Print"])
            #expect(await trial.happened("printed") != nil)
            try await trial.step("press", ["thing": page.n("button", "Book")])
            #expect(await trial.happened("booked") == ["did": "booked", "guest": "Ann", "room": "Attic", "nights": 4, "late": 1, "with": "Firewood"])
            let alert = try #require(try await trial.step("press", ["thing": page.n("button", "Cancel booking")]).state)
            #expect(alert.over == "alert")
            #expect(alert.cancel == alert.thing("button", "Keep it")?.n)
            try await trial.step("keys", ["keys": "escape"])
            #expect(await trial.happened("kept") != nil)
        }
    }

    @Test func seesADrawingAndClicksIntoIt() async throws {
        try await Trial.run(tab: "Board") { trial in
            let board = try await trial.look()
            #expect(board.thing("canvas") != nil)
            // The second square, by its place in the window.
            let step = try await trial.step("press", ["at": [142, 205]])
            #expect(await trial.happened("square") == ["did": "square", "n": 1, "on": 1])
            #expect(step.notes.contains(.looksDifferent))
            // What has a number is pressed by its number, and nothing beside the window.
            await refuses(.unclear) { try await trial.step("press", ["at": [150, 45]]) }
            await refuses(.unclear) { try await trial.step("press", ["at": [900, 45]]) }
        }
    }

    @Test func dragsInADrawing() async throws {
        try await Trial.run(tab: "Board") { trial in
            trial.person.does { $0.only = trial.app.pid }
            try await trial.step("drag", ["at": [68, 205], "to": [98, 285]])
            let moved = await trial.happened("moved")
            #expect(moved?["square"] == 0)
            #expect(moved?["y"] == 160)
        }
    }

    /// A window of another app over the way would get what is dropped.
    @Test func dragsNothingUnderAnotherWindow() async throws {
        try await Trial.run(tab: "Board") { trial in
            let board = try await trial.look()
            let frame = try #require(trial.person.windows.first { $0.pid == trial.app.pid }?.frame)
            trial.person.does { $0.above = ScreenWindow(id: 1, pid: 1, level: 0, frame: frame) }
            await refuses(.notPossible) { try await trial.step("drag", ["thing": board.n("image", "Receipt card"), "to": board.n("group", "Receipts")]) }
            #expect(await trial.happened("dropped", within: 0.3) == nil)
        }
    }

    /// Dropping is a thing of the whole screen. The window lies on top for it, small and in its corner.
    @Test func dropsACard() async throws {
        try await Trial.run("--on-top", tab: "Board") { trial in
            let board = try await trial.look()
            let step = try await trial.step("drag", ["thing": board.n("image", "Receipt card"), "to": board.n("group", "Receipts")])
            #expect(step.notes.contains(.systemDrag))
            #expect(await trial.happened("dropped") != nil)
        }
    }

    @Test func picturesHideThePassword() async throws {
        try await Trial.run { trial in
            let form = try await trial.look()
            let secret = try #require(form.thing("password")), field = try #require(form.thing("field", "Amount"))
            let answer = try await trial.ask("picture", ["window": 1], as: PictureAnswer.self)
            #expect(answer.hidden == 1)
            let image = try #require(Data(base64Encoded: answer.picture).flatMap(NSBitmapImageRep.init))
            #expect([image.pixelsWide, image.pixelsHigh] == answer.size)
            func darkness(_ thing: Thing) -> Int {
                (0..<thing.frame[2]).filter { x in
                    let color = image.colorAt(x: Int(Double(thing.frame[0] + x) * answer.scale), y: Int(Double(thing.frame[1] + thing.frame[3] / 2) * answer.scale))
                    return (color?.brightnessComponent ?? 1) < 0.02
                }.count
            }
            #expect(darkness(secret) == secret.frame[2])
            #expect(darkness(field) < field.frame[2] / 2)
            // Only one thing.
            let part = try await trial.ask("picture", ["window": 1, "thing": form.n("button", "Save"), "most": 200], as: PictureAnswer.self)
            #expect(part.size[0] <= 200)
            #expect(part.hidden == 0)
        }
    }
}
