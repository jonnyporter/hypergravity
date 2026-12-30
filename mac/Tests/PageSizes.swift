import SwiftUI
import XCTest

/// The real sheets, kept at their own size inside the window. No window is shown.
@MainActor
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

extension PictureBookTests {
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

/// A fixed screenshot canvas hides the minimum size AppKit picks for a sheet.
@MainActor
final class ConfirmationLayoutTests: XCTestCase {
    func testDeleteSessionKeepsItsWidthWhileDetailsChange() async throws {
        let prompt = SurePrompt(try XCTUnwrap(Sure.draft(method: "DELETE", path: "/api/sessions/1", body: nil)))
        prompt.edit()
        let window = try present(prompt)
        defer { window.contentViewController = nil }
        try await check(window, "loading")
        let question = Sure(title: "Delete session “Open Chrome”?", action: "Delete", facts: [],
                            undo: "Use “Undo” before the session is deleted.", reversible: true,
                            destructive: false, tasks: [.init(id: "1", title: "Open Chrome", project: "2026 Samples")])
        prompt.edit(question)
        await prompt.arm()
        try await check(window, "delete")
        prompt.edit(problem: Copy.Sure.unavailable)
        try await check(window, "retry")
        XCTAssertFalse(prompt.armed)
        XCTAssertFalse(prompt.finished)
    }

    func testRemovingPhoneShrinksToItsDetails() async throws {
        let path = "/api/devices/00000000-0000-4000-8000-000000000001"
        let prompt = SurePrompt(try XCTUnwrap(Sure.draft(method: "DELETE", path: path, body: nil)))
        prompt.edit()
        let window = try present(prompt)
        defer { window.contentViewController = nil }
        try await check(window, "checking-device")
        prompt.edit(Sure(title: "Remove device “iPhone”?", action: "Remove device", facts: [],
                         undo: "You can connect again.", reversible: true, destructive: false))
        await prompt.arm()
        try await check(window, "remove-device")
        let view = try XCTUnwrap(window.contentViewController?.view)
        XCTAssertLessThanOrEqual(view.bounds.height, view.fittingSize.height + 1)
        XCTAssertLessThan(view.bounds.height, 250)
        prompt.cancel()
    }

    func testNoticeAndLongForm() async throws {
        let notice = Copy.Updates.newsPrompt("0.1.0", notes: ["Fixed the window size."])
        let info = try present(notice)
        defer { info.contentViewController = nil }
        try await check(info, "notice")
        let tasks = (1...22).map { Sure.Item(id: "\($0)", title: "Review shipment \($0)", project: "Harbor") }
        let prompt = SurePrompt(Sure(title: "Merge all 22 sessions into main?", action: "Merge", facts: [],
                                     undo: "Use Undo before the next change.", reversible: true,
                                     destructive: false, tasks: tasks))
        let form = try sheet(SureSheet(prompt: prompt, editor: AnyView(TextField("Message", text: .constant("")))))
        defer { form.contentViewController = nil }
        try await check(form, "form", width: 320)
        XCTAssertEqual(try XCTUnwrap(form.contentView).bounds.height, 510, accuracy: 1)
    }

    func testHostChoicesRespectTheModelStateAndNarrowColumns() async throws {
        var model = ModelInfo(id: "remote", displayName: "Local model", loaded: true)
        model.computer = "Tower"
        let rows = [PlaceModel(id: "local", name: "Writer", loaded: true, borrowed: model)]
        let place = PlaceInfo(id: "paired", name: "Tower", route: "lan", os: "windows", models: rows)
        XCTAssertEqual(place.sharedLocalModels.map(\.id), ["remote"])
        XCTAssertTrue(PlaceInfo(id: "away", name: "Tower", state: .offline, models: rows).sharedLocalModels.isEmpty)
        XCTAssertTrue(PlaceInfo(id: "ssh", name: "Tower", kind: .ssh, models: rows).sharedLocalModels.isEmpty)
        for width: CGFloat in [320, 480] {
            let host = try sheet(
                HostChoices(place: place, useHere: { _ in }, workThere: {})
                    .type(.macRow).frame(width: width).background(HG.raised).environment(\.colorScheme, .dark)
            )
            defer { host.contentViewController = nil }
            try await check(host, "host-\(Int(width))", width: width, height: 380)
        }
    }

    func testSessionContextAndUnloadAtOverviewWidth() async throws {
        for (index, tokens) in [0, 94_228, 261_500, 300_000].enumerated() {
            let sample = SessionContext(used: tokens, limit: 262_144, estimated: index != 1,
                                        compacted: index == 2, canCompact: index == 1, busy: index == 3,
                                        revision: "sample", compactEstimate: index == 1 ? 18_000 : nil)
            XCTAssertEqual(sample.percent, ["0%", "36%", "99%", "100%"][index])
            XCTAssertEqual(sample.remaining, max(0, sample.limit - tokens))
            let window = try sheet(
                ContextPanel(value: sample, busy: sample.busy) { _ in }
                    .frame(width: 340).background(HG.raised).environment(\.colorScheme, .dark)
            )
            defer { window.contentViewController = nil }
            try await check(window, "context-\(index)", width: 340, height: 440)
        }
        let line = ModelNowLine(name: "Local model", detail: "Loaded", isLoaded: true)
        for before in [true, false] {
            let overview = try sheet(
                VStack {
                    if before { ModelNowText(line: line) }
                    else { CurrentModelLine(line: line, inUse: false, enabled: true) {} }
                }.padding(20).frame(width: 340).background(HG.raised).environment(\.colorScheme, .dark)
            )
            defer { overview.contentViewController = nil }
            try await check(overview, before ? "overview-before" : "overview-unload", width: 340, height: 160)
        }
    }

    func testModelDefaultsKeepTheSameLayoutAndShareTheWebSwitch() async throws {
        let helper = FakeToolsHelper()
        await helper.setSnapshot(ToolsSnapshot(web: ToolsWeb(enabled: true, provider: .duckDuckGo)))
        let tools = MacToolsStore(helper: helper, isReachable: true)
        await tools.loadSnapshot()
        var heights: [CGFloat] = []
        for length in [0, 1048576] {
            if length != 0 { await tools.toggleWeb(false) }
            XCTAssertEqual(tools.snapshot?.web.enabled, length == 0)
            let window = try sheet(
                VStack(alignment: .leading, spacing: 0) {
                    DefaultContextRow(length: .constant(length))
                    WebAccessSwitch(store: tools)
                }
                .padding(20)
                .frame(width: 456)
                .background(HG.raised)
                .environment(\.colorScheme, .dark)
            )
            defer { window.contentViewController = nil }
            try await check(window, length == 0 ? "model-defaults" : "model-fixed", height: 310)
            heights.append(try XCTUnwrap(window.contentView).bounds.height)
        }
        XCTAssertEqual(heights[0], heights[1], accuracy: 1)
        await tools.loadSnapshot()
        XCTAssertEqual(tools.snapshot?.web.enabled, false)
    }

    func testCloudSessionSheet() async throws {
        let item = CloudReceipt(id: "1", remote: nil, messages: ["Review the shipment"], local: nil)
        let window = try sheet(CloudPage(client: nil, folder: "Harbor", item: item) { _ in })
        defer { window.contentViewController = nil }
        try await check(window, "cloud", width: 590, height: 610)
        XCTAssertGreaterThanOrEqual(try XCTUnwrap(window.contentView).bounds.height, 400)
    }

    override func setUp() async throws {
        _ = NSApplication.shared
        if ProcessInfo.processInfo.environment["HG_NEW_PICTURES"] != nil { try PictureBookTests.registerFonts() }
    }

    private func present(_ prompt: SurePrompt) throws -> NSWindow {
        let window = prompt.makeWindow(over: nil)
        let controller = try XCTUnwrap(window.contentViewController)
        controller.viewWillAppear()
        controller.view.layoutSubtreeIfNeeded()
        controller.viewDidAppear()
        return window
    }

    private func sheet(_ content: some View) throws -> NSWindow {
        let controller = NSHostingController(rootView: content)
        // Measure the SwiftUI sheet, excluding the host's transient 32-point title bar.
        controller.safeAreaRegions = []
        let window = NSWindow(contentViewController: controller)
        window.styleMask = [.titled, .fullSizeContentView]
        window.titlebarAppearsTransparent = true
        window.titleVisibility = .hidden
        window.isReleasedWhenClosed = false
        controller.viewWillAppear()
        controller.view.layoutSubtreeIfNeeded()
        controller.viewDidAppear()
        return window
    }

    private func check(_ window: NSWindow, _ name: String, width: CGFloat = 456, height: CGFloat = 510) async throws {
        let view = try XCTUnwrap(window.contentViewController?.view)
        try await Task.sleep(for: .milliseconds(100))
        view.layoutSubtreeIfNeeded()
        XCTAssertFalse(window.isVisible)
        XCTAssertEqual(window.contentMinSize.width, width, accuracy: 1, name)
        XCTAssertEqual(view.bounds.width, width, accuracy: 1, name)
        XCTAssertLessThanOrEqual(view.bounds.height, height, name)
        if let path = ProcessInfo.processInfo.environment["HG_NEW_PICTURES"] {
            let bitmap = try XCTUnwrap(view.bitmapImageRepForCachingDisplay(in: view.bounds))
            view.cacheDisplay(in: view.bounds, to: bitmap)
            let data = try XCTUnwrap(bitmap.representation(using: .png, properties: [:]))
            try data.write(to: URL(fileURLWithPath: path).appending(path: "\(name).png"))
        }
    }
}
