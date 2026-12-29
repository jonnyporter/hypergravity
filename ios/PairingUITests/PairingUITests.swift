import XCTest

/// Run on an unpaired simulator. Never remove a pairing to set up a test.
@MainActor final class PairingUITests: XCTestCase {
    private func launch(large: Bool = false) -> XCUIApplication {
        XCUIDevice.shared.orientation = .portrait
        let app = XCUIApplication()
        app.launchArguments = ["-AppleLanguages", "(en)", "-AppleLocale", "en_US"]
        if large {
            app.launchArguments += ["-UIPreferredContentSizeCategoryName", "UICTContentSizeCategoryAccessibilityXXXL"]
        }
        app.launch()
        XCTAssertTrue(app.buttons["Scan pairing code"].waitForExistence(timeout: 10))
        return app
    }

    private func checkPage(_ app: XCUIApplication) {
        let bounds = app.windows.firstMatch.frame.insetBy(dx: -1, dy: -1)
        XCTAssertFalse(app.scrollViews.firstMatch.exists, "The pairing page must fit without scrolling")
        var lastEdge = bounds.minY
        for title in ["Scan pairing code", "Paste pairing link", "Talk on this iPhone"] {
            let button = app.buttons[title]
            XCTAssertTrue(button.isHittable, title)
            XCTAssertTrue(bounds.contains(button.frame), title)
            XCTAssertGreaterThanOrEqual(button.frame.height, 44, title)
            XCTAssertGreaterThanOrEqual(button.frame.minY, lastEdge, title)
            lastEdge = button.frame.maxY
        }
        for text in app.staticTexts.allElementsBoundByIndex {
            XCTAssertTrue(bounds.contains(text.frame), text.label)
            XCTAssertFalse(text.label.contains("your Mac"), text.label)
        }
    }

    private func capture(_ app: XCUIApplication, _ name: String) {
        #if targetEnvironment(simulator)
        guard app.state == .runningForeground, app.buttons["Scan pairing code"].exists else { return }
        // The application's screenshot can keep the portrait crop after rotation.
        let image = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
        image.name = name
        image.lifetime = .keepAlways
        add(image)
        #endif
    }

    private func rotate(_ app: XCUIApplication) {
        XCUIDevice.shared.orientation = .landscapeLeft
        // UIKit reports the new orientation before the window finishes rotating.
        let window = app.windows.firstMatch
        let rotated = NSPredicate { target, _ in
            guard let appWindow = target as? XCUIElement else { return false }
            let frame = appWindow.frame
            return frame.width > frame.height && frame.minX >= 0 && frame.minY >= 0
        }
        let ready = XCTNSPredicateExpectation(predicate: rotated, object: window)
        XCTAssertEqual(XCTWaiter.wait(for: [ready], timeout: 5), .completed)
    }

    func testFirstPageFits() {
        let app = launch()
        checkPage(app)
        let messages = app.staticTexts.allElementsBoundByIndex.map(\.label).joined(separator: " ")
        XCTAssertTrue(messages.contains("computer"))
        XCTAssertTrue(messages.contains("Pair a device"))
        XCTAssertTrue(messages.contains("camera"))
        XCTAssertTrue(messages.contains("Wi-Fi"))
        capture(app, "Portrait")
        rotate(app)
        defer { XCUIDevice.shared.orientation = .portrait }
        checkPage(app)
        capture(app, "Landscape")
    }

    func testLargeTextAndRotation() {
        let app = launch(large: true)
        checkPage(app)
        capture(app, "Large portrait")
        if app.buttons["Pairing help"].exists {
            app.buttons["Pairing help"].tap()
            XCTAssertTrue(app.alerts.firstMatch.waitForExistence(timeout: 4))
            let details = app.alerts.staticTexts.allElementsBoundByIndex.map(\.label).joined(separator: " ")
            XCTAssertTrue(details.contains("Pair a device"))
            XCTAssertTrue(details.contains("Wi-Fi"))
            app.alerts.buttons["Done"].tap()
        } else {
            XCTAssertTrue(app.staticTexts.matching(NSPredicate(format: "label CONTAINS 'Pair a device'")).firstMatch.exists)
        }
        rotate(app)
        defer { XCUIDevice.shared.orientation = .portrait }
        checkPage(app)
        capture(app, "Large landscape")
    }

    func testAllThreeDestinations() throws {
        #if !targetEnvironment(simulator)
        throw XCTSkip("Scanner navigation uses the simulator camera fallback.")
        #else
        let app = launch()
        for (action, destination) in [("Scan pairing code", "Scan code"),
                                      ("Paste pairing link", "Pair manually"),
                                      ("Talk on this iPhone", "On this iPhone")] {
            app.buttons[action].tap()
            XCTAssertTrue(app.staticTexts[destination].waitForExistence(timeout: 5))
            app.buttons["Back"].firstMatch.tap()
            XCTAssertTrue(app.buttons[action].waitForExistence(timeout: 5))
        }
        #endif
    }
}
