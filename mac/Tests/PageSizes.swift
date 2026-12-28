import SwiftUI
import XCTest

/// The real sheets, kept at their own size inside the window. No window is shown.
extension PictureBookTests {
    func drawPage<V: View>(_ name: String, phone: Bool, @ViewBuilder page: () -> V) throws {
        guard let path = ProcessInfo.processInfo.environment["HG_NEW_PICTURES"] else { return }
        let large = ProcessInfo.processInfo.environment["HG_BOOK_VARIANT"] == "large"
        let sizes = phone ? [(320, 568), (390, 844)] : [(820, 640), (1440, 900)]
        for (width, height) in sizes {
            try autoreleasepool {
                let content = page()
                    .environment(\.colorScheme, .dark).environment(\.displayScale, 1)
                    .dynamicTypeSize(large ? .accessibility5 : .large)
                    .frame(width: CGFloat(width), height: CGFloat(height))
                    .background(HG.raised)
                let host = NSHostingView(rootView: content)
                host.appearance = NSAppearance(named: .darkAqua)
                host.frame = NSRect(x: 0, y: 0, width: width, height: height)
                host.layoutSubtreeIfNeeded()
                let image = try XCTUnwrap(NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: width, pixelsHigh: height,
                    bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB,
                    bytesPerRow: 0, bitsPerPixel: 0))
                host.cacheDisplay(in: host.bounds, to: image)
                let data = try XCTUnwrap(image.representation(using: .png, properties: [:]))
                try data.write(to: URL(fileURLWithPath: path).appending(path: "\(name)-\(width).png"))
            }
        }
    }

    func testPermissionChoices() async throws {
        guard ProcessInfo.processInfo.environment["HG_NEW_PICTURES"] != nil else { return }
        try Self.registerFonts()
        for phone in [true, false] {
            for state in ["none", "some", "all", "later", "denied", "review"] {
                let source = SamplePermissions(phone: phone)
                let guide = PermissionGuide(source)
                defer { guide.cancel() }
                if state == "all" || state == "some" {
                    for item in source.report.listed where item != .disk && (state == "all" || item != .speech) {
                        source.report[item] = true
                    }
                }
                await guide.refresh()
                if state == "later" { while !guide.remaining.isEmpty { guide.skip() } }
                if state == "denied" {
                    source.denied = [.microphone, .notifications]
                    while let step = guide.remaining.first {
                        guide.allow(step, advance: true)
                        await guide.finishRequest()
                    }
                }
                let mac = phone && state == "later" ? SamplePermissions().report : AccessReport()
                try drawPage("permissions-" + state, phone: phone) {
                    PermissionSheet(guide: guide, mac: mac, review: state == "review", close: {})
                        .frame(width: phone ? nil : 500, height: phone ? nil : guide.remaining.isEmpty ? 640 : 400)
                }
            }
        }
    }

    func testSettingsPages() throws {
        guard ProcessInfo.processInfo.environment["HG_NEW_PICTURES"] != nil else { return }
        try Self.registerFonts()
        for page in [SettingsPage.general, .colors, .agents, .computer, .connection, .voice, .limits, .places] {
            let defaults = try TestDefaults.make(in: self)
            defaults.set(page.rawValue, forKey: SettingsPage.key)
            let app = AppModel(preferences: Preferences(defaults: defaults),
                               login: LoginItem(keeper: .init(read: { .off }, add: {}, remove: {}, openSettings: {})))
            app.setOverviewForTesting(models: [], agents: [])
            try drawPage("settings-" + page.rawValue, phone: false) {
                SettingsView().environment(app).defaultAppStorage(defaults)
            }
        }
    }
}
