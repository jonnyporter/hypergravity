import CoreGraphics
import Foundation
import Testing
@testable import HandsKit

@Suite struct StageTests {
    private func window(_ id: CGWindowID, of pid: pid_t, x: CGFloat = 0, level: Int = 0) -> ScreenWindow {
        ScreenWindow(id: id, pid: pid, level: level, frame: CGRect(x: x, y: 0, width: 100, height: 100))
    }

    @Test func seesThatAWindowCameUp() {
        let theirs = window(10, of: 1), ours = window(20, of: 2), third = window(30, of: 3)
        #expect(Stage.isLifted(2, [theirs, ours, third], [ours, theirs, third]))
        #expect(!Stage.isLifted(2, [theirs, ours, third], [theirs, ours, third]))
        // Somebody else came up or went away.
        #expect(!Stage.isLifted(2, [theirs, ours, third], [theirs, third, ours]))
        #expect(!Stage.isLifted(2, [theirs, ours], [theirs, ours, window(40, of: 4)]))
    }

    @Test func theAppsWithTheNearestWindowComeFirst() {
        func app(_ name: String, _ pid: Int32?) -> AppInfo { AppInfo(id: name, name: name, pid: pid, isRunning: pid != nil, isFront: false) }
        let far = window(10, of: 1), near = window(20, of: 2), sign = window(5, of: 3, level: 25)
        let sorted = Apps.nearest([app("far", 1), app("hidden", 4), app("sign", 3), app("near", 2)], windows: [sign, near, far, window(21, of: 2)], hovered: 1)
        #expect(sorted.map(\.name) == ["near", "far", "hidden", "sign"])
        #expect(sorted.map(\.isOnScreen) == [true, true, false, false])
        #expect(sorted.map(\.isHovered) == [false, true, false, false])
    }

    @Test func aFirstWindowOverOthersCameUpToo() {
        #expect(Stage.isLifted(2, [window(10, of: 1)], [window(20, of: 2), window(10, of: 1)]))
        #expect(!Stage.isLifted(2, [window(10, of: 1)], [window(10, of: 1), window(20, of: 2)]))
    }

    @Test func menusOfTheScreenDoNotCount() {
        let bar = window(5, of: 9, level: 25)
        #expect(!Stage.isLifted(2, [bar, window(20, of: 2)], [window(20, of: 2), bar]))
    }

    /// Many apps have a sign in the menu bar, and that lies over everything.
    @Test func aSignInTheMenuBarHidesNothing() {
        let sign = window(21, of: 2, level: 25), theirs = window(10, of: 1), ours = window(20, of: 2)
        #expect(Stage.isLifted(2, [sign, theirs, ours], [sign, ours, theirs]))
        #expect(!Stage.isLifted(2, [sign, theirs, ours], [sign, theirs, ours]))
        #expect(!Stage.isLifted(2, [theirs, ours], [sign, theirs, ours]))
    }

    @Test func onlyAWindowThatHidesSomethingIsInTheWay() {
        let theirs = window(10, of: 1)
        #expect(Stage.covers(2, theirs, [window(20, of: 2, x: 50), theirs]))
        #expect(!Stage.covers(2, theirs, [window(20, of: 2, x: 200), theirs]))
        #expect(!Stage.covers(2, theirs, [theirs, window(20, of: 2)]))
    }

    @Test func aCoveredPlaceIsNoPlaceToDropThings() {
        let list = [window(10, of: 1, x: 50), window(20, of: 2)]
        #expect(Stage.isCovered(20, at: CGPoint(x: 75, y: 10), in: list))
        #expect(!Stage.isCovered(20, at: CGPoint(x: 25, y: 10), in: list))
        // Windows of the app itself are no strangers, and one that is not on the screen can't be used.
        #expect(!Stage.isCovered(20, at: CGPoint(x: 25, y: 10), in: [window(21, of: 2), window(20, of: 2)]))
        #expect(Stage.isCovered(99, at: .zero, in: list))
        // A clear window over the whole screen covers nothing where a click goes through it.
        #expect(!Stage.isCovered(20, at: CGPoint(x: 75, y: 10), in: list) { _ in 2 })
        #expect(Stage.isCovered(20, at: CGPoint(x: 75, y: 10), in: list) { _ in 1 })
    }

    @Test func onlyHttpAndHttpsUrlsMayBeOpened() throws {
        #expect(try Apps.webURL("https://example.com/search?q=1").absoluteString == "https://example.com/search?q=1")
        #expect(try Apps.webURL("  http://localhost:8080/app ").absoluteString == "http://localhost:8080/app")
        for bad in ["", "javascript:alert(1)", "file:///etc/passwd", "ssh://host", "https://", "not a url"] {
            #expect(throws: Trouble.self) { _ = try Apps.webURL(bad) }
        }
        let decoded = try JSONDecoder().decode(Question.self, from: Data(#"{"id":1,"do":"open","app":"com.google.Chrome","url":"https://example.com"}"#.utf8))
        #expect(decoded.url == "https://example.com")
    }
}
