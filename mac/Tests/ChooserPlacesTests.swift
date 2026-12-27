import AppKit
import XCTest

/// Where the chooser hangs, and what that means for the window below it. No window is ever shown here.
@MainActor
final class ChooserPlacesTests: XCTestCase {
    /// Hangs on another one without being shown, which `addChildWindow` can't promise.
    private final class Hanging: NSWindow {
        var below: NSWindow?
        override var parent: NSWindow? {
            get { below }
            set { below = newValue }
        }

        init(on below: NSWindow? = nil) {
            self.below = below
            super.init(contentRect: NSRect(x: 0, y: 0, width: 10, height: 10), styleMask: .borderless, backing: .buffered, defer: true)
            isReleasedWhenClosed = false
        }
    }

    func testWhatOpensAboveThePanelBelongsToIt() {
        let panel = Hanging(), list = Hanging(on: panel), menu = Hanging(on: list), other = Hanging()
        XCTAssertTrue(list.isAbove(panel))
        XCTAssertTrue(menu.isAbove(panel))
        XCTAssertFalse(panel.isAbove(panel))
        XCTAssertFalse(panel.isAbove(list))
        XCTAssertFalse(other.isAbove(panel))
        XCTAssertFalse(list.isAbove(nil))
    }

    func testChoosingAnotherOpensTheListEveryTime() {
        let window = WindowModel()
        let first = window.whoRequest
        window.askWho()
        window.askWho()
        XCTAssertEqual(window.whoRequest, first + 2)
    }
}
