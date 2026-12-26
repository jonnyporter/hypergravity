import CoreGraphics
import Testing
@testable import HandsKit

@Suite struct NumbersTests {
    /// Elements that differ and never answer. Nothing is asked of them here.
    private func thing(_ id: pid_t, _ role: String = "button", _ name: String = "Save", x: CGFloat = 0) -> (element: Element, sign: Numbers.Sign) {
        (Element.app(id), Numbers.Sign(role: role, name: name, section: nil, frame: CGRect(x: x, y: 0, width: 10, height: 10)))
    }

    @Test func aThingKeepsItsNumber() {
        var numbers = Numbers()
        #expect(numbers.number([thing(1), thing(2, "button", "Send")]) == [1, 2])
        #expect(numbers.number([thing(3, "text", "Hello"), thing(2, "button", "Send"), thing(1)]) == [3, 2, 1])
        // Also when it was away for a while, as behind a sheet.
        #expect(numbers.number([thing(4, "button", "Cancel")]) == [4])
        #expect(numbers.number([thing(1), thing(2, "button", "Send")]) == [1, 2])
    }

    @Test func aPageThatDrewItselfAgainKeepsItsNumbers() {
        var numbers = Numbers()
        _ = numbers.number([thing(1), thing(2, x: 50)])
        #expect(numbers.number([thing(11), thing(12, x: 50)]) == [1, 2])
    }

    @Test func somethingElseGetsANewNumber() {
        var numbers = Numbers()
        _ = numbers.number([thing(1)])
        #expect(numbers.number([thing(5, "button", "Send")]) == [2])
        #expect(numbers.number([thing(6, "button", "Send", x: 200)]) == [3])
    }

    @Test func twoWindowsNeverShareANumber() {
        let counter = Counter()
        var one = Numbers(counter), two = Numbers(counter)
        #expect(one.number([thing(1), thing(2, "button", "Send")]) == [1, 2])
        #expect(two.number([thing(3), thing(4, "button", "Send")]) == [3, 4])
        #expect(one.number([thing(2, "button", "Send"), thing(5, "text", "Sent")]) == [2, 5])
    }

    @Test func aSearchLeavesTheOthersAsTheyAre() {
        var numbers = Numbers()
        _ = numbers.number([thing(1), thing(2, "button", "Send")])
        #expect(numbers.number([thing(7, "row", "R-1"), thing(2, "button", "Send")], isWhole: false) == [3, 2])
        #expect(numbers.number([thing(11), thing(2, "button", "Send")]) == [1, 2])
        #expect(numbers.number([thing(7, "row", "R-1")]) == [3])
    }
}
