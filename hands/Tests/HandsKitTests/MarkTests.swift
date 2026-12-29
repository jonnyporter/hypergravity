import CoreGraphics
import Testing
@testable import HandsKit

/// What a yes is tied to.
@Suite struct MarkTests {
    private func thing(_ n: Int, _ role: String, _ name: String, _ value: String? = nil, _ states: [String] = []) -> Thing {
        Thing(n: n, role: role, name: name, value: value, length: nil, states: states, section: nil, row: nil, frame: [0, 0, 10, 10], identifier: nil, isWeb: false, isSecret: false)
    }

    private func window(_ things: [Thing], _ states: [String] = []) -> WindowState {
        WindowState(app: AppName(id: "a", name: "A"), window: 1, title: "Bill", size: [100, 100], states: states, things: things, more: 0, others: [])
    }

    @Test func aFieldTakesItsTextBackAfterLeaving() {
        let deed = Desk.Deed(mark: nil)
        deed.written = (2, "Rent")
        var notes = Set<StepAnswer.Note>()
        func read(at milliseconds: Int) -> WindowState {
            window([thing(2, "field", "Note", milliseconds < 25 ? "Rent" : "Old")])
        }
        deed.checkWrite(in: read(at: Desk.firstRead), notes: &notes)
        #expect(notes.isEmpty)
        deed.checkWrite(in: read(at: Desk.firstRead + Desk.quietRead), notes: &notes)
        #expect(notes == [.changedByApp])
    }

    @Test func countsWhatAPersonWouldWantToKnow() {
        let before = window([thing(1, "text", "Send $10.00 to Alice"), thing(2, "field", "Note", "Rent"), thing(3, "row", "Monday", nil, ["selected"]), thing(4, "slider", "Tip", "5")])
        let changes: [(inout WindowState) -> Void] = [
            { $0.things[0].name = "Send $10,000.00 to Alice" }, { $0.things[1].value = "Rent and more" }, { $0.things[2].name = "Tuesday" },
            { $0.things[3].value = "50" }, { $0.title = "Another bill" }, { $0.over = "sheet" }, { $0.things.append(thing(5, "text", "To: eve@example.com")) },
        ]
        for (index, change) in changes.enumerated() {
            var after = before
            change(&after)
            #expect(after.makeMark() != before.makeMark(), "\(index)")
        }
    }

    @Test func doesNotCountWhatChangesByItself() {
        var after = window([thing(1, "text", "12:04"), thing(2, "row", "One more message")])
        #expect(window([thing(1, "text", "12:03")]).makeMark() == after.makeMark())
        // In a question every word counts, only a clock does not.
        after.states = ["modal"]
        var later = after
        later.things[0].name = "12:05"
        #expect(after.makeMark() != later.makeMark())
        #expect(after.makeMark(besides: [1]) == later.makeMark(besides: [1]))
    }

    /// Not even something that never rests may change how much it is.
    @Test func anAmountAlwaysCounts() {
        let before = window([thing(1, "text", "$10")]), after = window([thing(1, "text", "$11")])
        #expect(before.makeMark(besides: [1]) != after.makeMark(besides: [1]))
        for text in ["Total 12.50 EUR", "CHF 3", "€5", "a@b.example"] { #expect(WindowState.isWeighty(text)) }
        for text in ["12:04", "3 new messages", "Kroner", "Send"] { #expect(!WindowState.isWeighty(text)) }
    }

    @Test func aClockIsNoChange() {
        let before = window([thing(1, "text", "1"), thing(2, "text", "Ready")])
        var after = before
        after.things[0].name = "20"
        #expect(!after.isLike(before, besides: []))
        #expect(after.isLike(before, besides: [1]))
        after.things[1].name = "Done"
        #expect(!after.isLike(before, besides: [1]))
    }

    @Test func aYesStaysWithTheSameControlAndDestination() {
        var before = window([thing(1, "link", "Open"), thing(2, "field", "Name", "Jane"), thing(3, "field", "Note")])
        before.focused = 2
        before.things[0].address = "https://shop.example/order"
        let changes: [(inout WindowState) -> Void] = [
            { $0.things[0].address = "https://shop.example/pay" },
            { $0.things[1].value = "Jill" }, { $0.focused = 3 }, { $0.states = ["modal"] },
        ]
        for change in changes {
            var after = before
            change(&after)
            #expect(before.makeMark(besides: [2]) != after.makeMark(besides: [2]))
        }
    }

    @Test func theSiteOfTheWindowCounts() {
        var before = window([thing(1, "text", "Hello")])
        before.site = "bank.example"
        before.address = "https://bank.example/a"
        var sameSite = before
        sameSite.address = "https://bank.example/b"
        #expect(sameSite.makeMark() == before.makeMark())
        var otherSite = before
        otherSite.site = "other.example"
        #expect(otherSite.makeMark() != before.makeMark())
        var noSite = before
        noSite.site = nil
        #expect(noSite.makeMark() != before.makeMark())
    }

    @Test func theSiteOfAThingCounts() {
        var before = window([thing(1, "field", "Note", "Rent"), thing(2, "heading", "Transfer"), thing(3, "text", "Send $10.00"), thing(4, "button", "Send")])
        before.site = "shop.example"
        before.default = 4
        for index in before.things.indices {
            before.things[index].isWeb = true
            before.things[index].site = "pay.example"
        }
        for index in before.things.indices {
            var after = before
            after.things[index].site = "other.example"
            #expect(after.makeMark() != before.makeMark(), "\(index)")
        }
    }

    @Test func pointerAndHoveredDoNotChangeMarkOrEquality() {
        let before = window([thing(1, "button", "Save")])
        var after = before
        after.hovered = 1
        after.pointer = [15, 25]
        #expect(after.makeMark() == before.makeMark())
        #expect(after.isLike(before, besides: []))
    }

    @Test func resolveHoverFallsBackToSmallestItemAndOmitsSecrets() {
        let windowFrame = CGRect(x: 100, y: 50, width: 400, height: 300)
        let big = Reader.Found(element: .app(1), role: "table", name: "List", frame: CGRect(x: 110, y: 60, width: 300, height: 200))
        let button = Reader.Found(element: .app(2), role: "button", name: "Send", frame: CGRect(x: 150, y: 100, width: 60, height: 24))
        let secret = Reader.Found(element: .app(3), role: "password", name: "PIN", frame: CGRect(x: 250, y: 100, width: 80, height: 24), isSecret: true)
        let found: [Int: Reader.Found] = [1: big, 2: button, 3: secret]
        let byElement: [Element: Int] = [.app(1): 1, .app(2): 2, .app(3): 3]

        let direct = Desk.resolveHover(pointer: CGPoint(x: 170, y: 110), windowFrame: windowFrame, byElement: byElement, found: found, secrets: [secret.frame]) { _ in .app(2) }
        #expect(direct.hovered == 2 && direct.pointer == [70, 60])

        let fallback = Desk.resolveHover(pointer: CGPoint(x: 170, y: 110), windowFrame: windowFrame, byElement: byElement, found: found, secrets: [secret.frame]) { _ in nil }
        #expect(fallback.hovered == 2 && fallback.pointer == [70, 60])

        let empty = Desk.resolveHover(pointer: CGPoint(x: 450, y: 300), windowFrame: windowFrame, byElement: byElement, found: found, secrets: [secret.frame]) { _ in nil }
        #expect(empty.hovered == nil && empty.pointer == [350, 250])

        let onSecretRect = Desk.resolveHover(pointer: CGPoint(x: 280, y: 110), windowFrame: windowFrame, byElement: byElement, found: found, secrets: [secret.frame]) { _ in .app(1) }
        #expect(onSecretRect.hovered == nil && onSecretRect.pointer == nil)

        let onSecretElement = Desk.resolveHover(pointer: CGPoint(x: 170, y: 110), windowFrame: windowFrame, byElement: byElement, found: found, secrets: []) { _ in .app(3) }
        #expect(onSecretElement.hovered == nil && onSecretElement.pointer == nil)
    }
}
