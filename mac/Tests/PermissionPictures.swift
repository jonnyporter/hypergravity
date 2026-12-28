import AppKit
import SwiftUI
import XCTest

extension PictureBookTests {
    func testPermissionPages() async throws {
        guard let path = ProcessInfo.processInfo.environment["HG_PERMISSION_PICTURES"] else { return }
        try Self.registerFonts()
        let large = ProcessInfo.processInfo.environment["HG_BOOK_VARIANT"] == "large"
        func draw(_ guide: PermissionGuide) throws {
            let size = CGSize(width: 500, height: guide.remaining.isEmpty ? 640 : 400)
            let item = guide.remaining.first?.first
            let page = PermissionSheet(guide: guide, close: {})
                .frame(width: size.width, height: size.height)
                .environment(\.colorScheme, .dark)
                .environment(\.dynamicTypeSize, large ? .accessibility5 : .large)
            let view = NSHostingView(rootView: page)
            view.appearance = NSAppearance(named: .darkAqua)
            view.frame = CGRect(origin: .zero, size: size)
            view.layoutSubtreeIfNeeded()
            let image = try XCTUnwrap(view.bitmapImageRepForCachingDisplay(in: view.bounds))
            view.cacheDisplay(in: view.bounds, to: image)
            let data = try XCTUnwrap(image.representation(using: .png, properties: [:]))
            let state = guide.waiting == nil ? "" : "-waiting"
            let name = "mac-\(item?.rawValue ?? "list")\(state)\(large ? "-large" : "").png"
            try data.write(to: URL(fileURLWithPath: path).appendingPathComponent(name))
        }

        // A hosting view cancels its guide on disappearance. Each picture owns its own guide.
        for index in 0...PermissionGuide.steps.count {
            for waiting in [false, true] {
                let source = SamplePermissions()
                let guide = PermissionGuide(source)
                defer { guide.cancel() }
                if index == PermissionGuide.steps.count {
                    for item in source.report.listed where ![.screen, .speech, .disk].contains(item) {
                        source.report[item] = true
                    }
                }
                await guide.refresh()
                for _ in 0..<index { guide.skip() }
                if waiting {
                    guard let item = guide.remaining.first?.first,
                          [.accessibility, .screen, .login].contains(item) else { continue }
                    source.denied.insert(item)
                    guide.allow([item], advance: true)
                    for _ in 0..<100 where guide.waiting == nil {
                        try await Task.sleep(for: .milliseconds(10))
                    }
                    XCTAssertEqual(guide.waiting, item)
                }
                try draw(guide)
            }
        }
    }
}
