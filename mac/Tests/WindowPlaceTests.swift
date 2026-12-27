import AppKit
import SwiftUI
import XCTest

@MainActor
final class WindowPlaceTests: XCTestCase {
    /// They came up beside the middle: they were placed first and got their size afterwards.
    func testSmallWindowsOpenInTheMiddleOfTheAppsWindow() async throws {
        guard let screen = NSScreen.main else { throw XCTSkip("no screen") }
        let desk = Desk(app: AppModel())
        defer { desk.windows.forEach { $0.window.close() } }
        desk.openMain()
        let main = try XCTUnwrap(desk.windows.first?.window)
        let space = screen.visibleFrame
        main.setFrame(NSRect(x: space.midX - 420, y: space.midY - 290, width: 900, height: 620), display: false)
        for (name, open) in [("pairing", { desk.openPairing() }), ("about", { desk.openAbout() }), ("settings", { desk.openSettings() })] {
            open()
            let window = try XCTUnwrap(desk.windows.last?.window)
            XCTAssertFalse(window === main, name)
            let first = window.frame
            for _ in 0..<10 { try await Task.sleep(for: .milliseconds(40)) }
            XCTAssertGreaterThan(window.frame.width, 200, name)
            XCTAssertEqual(window.frame.midX, main.frame.midX, accuracy: 1, name)
            XCTAssertEqual(first.width, window.frame.width, accuracy: 1, "\(name) got another width after it was placed")
            window.close()
        }
    }

    func testAWindowStaysOnTheScreen() {
        let screen = NSRect(x: 0, y: 60, width: 1400, height: 800)
        let size = NSSize(width: 880, height: 460)
        XCTAssertEqual(NSWindow.middle(of: NSRect(x: 100, y: 100, width: 1000, height: 700), for: size, within: screen),
                       NSRect(x: 160, y: 220, width: 880, height: 460))
        // The app's window hangs over the right and the lower edge.
        XCTAssertEqual(NSWindow.middle(of: NSRect(x: 1000, y: -300, width: 1000, height: 400), for: size, within: screen),
                       NSRect(x: 520, y: 60, width: 880, height: 460))
        // Too high for the screen: its title bar can still be reached.
        XCTAssertEqual(NSWindow.middle(of: screen, for: NSSize(width: 600, height: 900), within: screen).maxY, screen.maxY)
    }

    /// As wide as every other icon in the Dock: 824 of 1,024.
    func testAChosenIconHasTheMarginOfAllIcons() throws {
        let picture = NSImage(size: NSSize(width: 256, height: 256), flipped: false) { NSColor.red.setFill(); $0.fill(); return true }
        let image = try XCTUnwrap(DeviceIcon.framed(picture))
        let rep = try XCTUnwrap(image.representations.first as? NSBitmapImageRep)
        func alpha(_ x: Int, _ y: Int) -> CGFloat { rep.colorAt(x: x, y: y)?.alphaComponent ?? 0 }
        XCTAssertEqual(alpha(256, 256), 1)
        XCTAssertEqual(alpha(52, 256), 1, accuracy: 0.01)
        XCTAssertLessThan(alpha(47, 256), 0.2)
        XCTAssertLessThan(alpha(464, 256), 0.2)
        XCTAssertEqual(alpha(20, 256), 0, accuracy: 0.01)
        // The shadow falls downwards.
        XCTAssertGreaterThan(alpha(256, 466), alpha(256, 45))
    }
}
