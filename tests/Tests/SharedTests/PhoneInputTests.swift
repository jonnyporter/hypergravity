import XCTest
@testable import Shared

final class PhoneInputTests: XCTestCase {
    func testTrackpadMapsSmallStrokesAndClampsAtEachScreenEdge() {
        var cursor = RemotePointer()
        XCTAssertEqual(cursor.point, [0.5, 0.5])
        cursor.move(dx: 1, dy: -1, width: 390, height: 200)
        XCTAssertTrue((0.5...0.503).contains(cursor.x))
        XCTAssertTrue((0.495..<0.5).contains(cursor.y))
        cursor.move(dx: 600, dy: -400, width: 390, height: 200)
        XCTAssertEqual(cursor.point, [1, 0])
        cursor.move(dx: -600, dy: 400, width: 390, height: 200)
        XCTAssertEqual(cursor.point, [0, 1])
        cursor.move(dx: .nan, dy: 20, width: 390, height: 200)
        cursor.move(dx: 100, dy: 100, width: 0, height: 200)
        XCTAssertEqual(cursor.point, [0, 1])
        for i in -300...300 {
            cursor.move(dx: Double(i % 29), dy: Double(i % 17), width: 160, height: 91)
            XCTAssertTrue(cursor.point.allSatisfy { (0...1).contains($0) })
        }
    }

    func testModifiersAreForOneClickOnly() {
        for kind in ["tap", "double", "right"] {
            var keys: Set<String> = ["shift", "cmd"]
            XCTAssertNil(PhoneInput(kind: "scroll").taking(&keys).modifiers)
            let input = PhoneInput(kind: kind, at: [0.5, 0])
            XCTAssertEqual(input.taking(&keys).modifiers, ["cmd", "shift"])
            XCTAssertNil(input.taking(&keys).modifiers)
        }
    }

    func testAStillHoldClicksOnlyOnReleaseAndADragFollowsTheFinger() {
        var hold = PhoneHold(start: [0.2, 0])
        XCTAssertNil(hold.change([0.21, 0], moved: false))
        XCTAssertNil(hold.finish(at: [0.21, 0], cancelled: true))
        XCTAssertEqual(hold.finish(at: [0.21, 0], cancelled: false), PhoneInput(kind: "right", at: [0.2, 0]))
        XCTAssertEqual(hold.change([0.5, 0], moved: true), PhoneInput(kind: "dragStart", at: [0.2, 0]))
        XCTAssertNil(hold.change([0.6, 0.2], moved: true))
        let move = PhoneInput(kind: "dragMove", at: [0.6, 0.2])
        XCTAssertEqual(hold.tick(keepAlive: false), move)
        XCTAssertNil(hold.tick(keepAlive: false))
        XCTAssertEqual(hold.tick(keepAlive: true), move)
        XCTAssertEqual(hold.finish(at: nil, cancelled: true), PhoneInput(kind: "dragEnd", at: [0.6, 0.2]))
        XCTAssertEqual(hold.finish(at: [1, 0], cancelled: false), PhoneInput(kind: "dragEnd", at: [1, 0]))
    }
}
