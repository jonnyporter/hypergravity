import AppKit
import SwiftUI
import XCTest

final class PageIconTests: XCTestCase {
    /// In a narrow window the pages beside a conversation are icons without a word, so no two of them may be the same.
    func testEveryPageBesideAConversationHasItsOwnIcon() {
        let icons = WindowModel.Side.allCases.map(\.icon)
        XCTAssertEqual(Set(icons).count, icons.count)
    }

    /// Their names appear under the pointer together with the keys that open them.
    @MainActor
    func testThePagesThatAreAlwaysThereShowTheirKeys() {
        for side in [WindowModel.Side.changes, .checks, .preview, .files, .plan] {
            XCTAssertFalse((side.keys ?? "").isEmpty, side.rawValue)
        }
    }

    /// A menu with nothing to read inside its label is passed by, even when the menu itself has a name.
    @MainActor
    func testVoiceOverReachesWhatIsOnlyDrawn() {
        let row = HStack {
            IconButton(.copy, "Copy") {}
            RoundButton(.send, "Send") {}
            MoreMenu(label: "More") { Button("One") {} }
            MoreMenu(icon: .bookmark, label: "Views") { Button("One") {} }
        }
        let host = NSHostingView(rootView: row.environment(\.accessibilityEnabled, true))
        host.frame = CGRect(x: 0, y: 0, width: 300, height: 60)
        let surface = NSWindow(contentRect: host.bounds, styleMask: .borderless, backing: .buffered, defer: true)
        surface.contentView = host
        defer { surface.contentView = nil }
        host.layoutSubtreeIfNeeded()
        XCTAssertFalse(surface.isVisible)
        let names = (host.accessibilityChildrenInNavigationOrder() ?? []).map { item in
            ["accessibilityLabel", "accessibilityTitle"].compactMap { key -> String? in
                let value = (item as AnyObject).value(forKey: key)
                return (value as? NSAttributedString)?.string ?? value as? String
            }.first { !$0.isEmpty }
        }
        XCTAssertEqual(names, ["Copy", "Send", "More", "Views"])
    }
}
