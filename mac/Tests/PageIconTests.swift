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

    /// The place around an icon grows with large type, the edge of the text stays where it is.
    @MainActor
    func testIconsStandAtTheEdgeOfTheTextInEverySizeOfType() throws {
        func lastInk(_ type: DynamicTypeSize) throws -> Int {
            let row = HStack(spacing: 0) {
                Spacer(minLength: 0)
                IconButton(.new, "New") {}.atEdge(.trailing)
            }
            let renderer = ImageRenderer(content: row.frame(width: 120, height: 60).dynamicTypeSize(type))
            renderer.scale = 2
            let image = try XCTUnwrap(renderer.cgImage)
            let ink = try Self.ink(of: image)
            return try XCTUnwrap((0..<image.width).last { x in (0..<image.height).contains { ink[$0 * image.width + x] > 60 } })
        }
        let edge = try lastInk(.large)
        XCTAssertGreaterThan(edge, 220)
        XCTAssertEqual(try lastInk(.accessibility1), edge)
        XCTAssertEqual(try lastInk(.accessibility5), edge)
    }

    /// Where there is little room in very large type the plan's line gets shorter instead of running
    /// into the line above it.
    @MainActor
    func testThePlanStaysWholeWhereThereIsLittleRoom() throws {
        let steps = [PlanStep(title: "Read the files", status: .done), PlanStep(title: "Cover files with missing dates", status: .inProgress)]
        let plan = try XCTUnwrap(PlanProgress(steps: steps))
        func picture(offered: CGFloat?) throws -> (height: Int, startsWithSteps: Bool) {
            let renderer = ImageRenderer(content: PlanStrip(progress: plan).dynamicTypeSize(.accessibility3))
            renderer.proposedSize = ProposedViewSize(width: 320, height: offered)
            let image = try XCTUnwrap(renderer.cgImage)
            let ink = try Self.ink(of: image)
            // The steps are the only thing that goes from one side to the other.
            let isLine = (0..<8).contains { y in ink[(y * image.width)..<((y + 1) * image.width)].filter { $0 > 60 }.count > image.width * 9 / 10 }
            return (image.height, isLine)
        }
        let whole = try picture(offered: nil), short = try picture(offered: 20)
        XCTAssertTrue(whole.startsWithSteps)
        XCTAssertTrue(short.startsWithSteps)
        XCTAssertLessThan(short.height, whole.height)
    }

    private static func ink(of image: CGImage) throws -> [UInt8] {
        let context = try XCTUnwrap(CGContext(
            data: nil, width: image.width, height: image.height, bitsPerComponent: 8, bytesPerRow: image.width,
            space: CGColorSpaceCreateDeviceGray(), bitmapInfo: CGImageAlphaInfo.alphaOnly.rawValue
        ))
        context.draw(image, in: CGRect(x: 0, y: 0, width: image.width, height: image.height))
        let data = try XCTUnwrap(context.data)
        return Array(UnsafeRawBufferPointer(start: data, count: image.width * image.height))
    }
}
