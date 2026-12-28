import AppKit
import SwiftUI
import XCTest
@testable import Phone
extension PermissionTests {
    func testPermissionPages() async throws {
        guard let path = ProcessInfo.processInfo.environment["HG_PERMISSION_PICTURES"] else { return }
        for name in ["Geist-Regular", "GeistMono-Regular"] {
            let url = URL(fileURLWithPath: path).appendingPathComponent("../code/shared/Fonts/\(name).ttf")
            CTFontManagerRegisterFontsForURL(url as CFURL, .process, nil)
        }
        let source = SamplePermissions(phone: true)
        let guide = PermissionGuide(source)
        await guide.refresh()
        let mac = AccessReport(states: ["desktop": true, "documents": false, "downloads": true,
                                       "screen": false, "network": false, "login": true, "notifications": false])
        let size = CGSize(width: 390, height: 770)
        let large = ProcessInfo.processInfo.environment["HG_BOOK_VARIANT"] == "large"
        while true {
            if guide.remaining.isEmpty {
                for item in source.report.listed where ![.screen, .speech, .disk].contains(item) {
                    source.report[item] = true
                }
                await guide.refresh()
            }
            let item = guide.remaining.first?.first
            let page = PermissionSheet(guide: guide, mac: mac, close: {})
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
            let name = "phone-\(item?.rawValue ?? "list")\(large ? "-large" : "").png"
            try data.write(to: URL(fileURLWithPath: path).appendingPathComponent(name))
            if item == nil { break }
            guide.skip()
        }
    }
}
