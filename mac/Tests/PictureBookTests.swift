import AppKit
import Metal
import QuartzCore
import SwiftUI
import XCTest

/// Run through picture-book.sh. All fixture text is local to this test.
@MainActor final class PictureBookTests: XCTestCase {
    private final class RecordedChecks: ChecksHelper {
        func fetchChecks(sessionID: String) async throws -> CheckList {
            CheckList(checks: [
                Check(id: "days", name: "DeliveryTests", command: "swift test", isChosen: true,
                      result: .init(state: .failed, passed: 83, failed: 1, seconds: 12,
                                    firstFailure: "Expected Friday in Boise, got Saturday",
                                    failures: ["testFridayCutoff"], output: "DeliveryTests.swift:57: testFridayCutoff failed")),
                Check(id: "format", name: "Formatting", command: "swift format lint", isChosen: true,
                      result: .init(state: .passed, passed: 21, seconds: 2))
            ], byItself: true)
        }

        func runChecks(sessionID: String, only check: String?) async throws -> Work? { nil }
        func stopChecks(sessionID: String) async throws -> Work? { nil }
        func chooseChecks(sessionID: String, _ checks: [ChosenCheck]) async throws -> Work? { nil }
        func setChecksByItself(_ isOn: Bool, project path: String) async throws {}
        func setCheckRounds(_ rounds: Int, project path: String) async throws {}
    }

    func testTableHeadersStayWholeAtLargeType() throws {
        let text = "| Destination | Before | After |\n| --- | --- | --- |\n| Boise | Saturday | Friday |"
        func height(_ width: CGFloat) -> CGFloat {
            let view = MessageText(text: text).dynamicTypeSize(.accessibility1)
                .frame(width: width).fixedSize(horizontal: false, vertical: true)
            let size = NSHostingView(rootView: view).fittingSize
            XCTAssertEqual(size.width, width, accuracy: 1)
            return size.height
        }
        XCTAssertGreaterThan(height(280), 0)
        XCTAssertEqual(height(280), height(600), accuracy: 1)
    }

    func testChangedTestAtPhoneAndDesktopWidths() throws {
        let prefix = String(repeating: "input.", count: 30)
        let finding = GuardFinding(id: "gate", path: "test_door.py", name: "entry",
                                   before: prefix + "assertFalse(B13)", after: prefix + "assertTrue(B13)")
        let parts = TestComparison.parts(finding.before, against: finding.after, full: false)
        XCTAssertTrue(parts.contains { $0.1 && $0.0 == "assertFalse" })
        XCTAssertLessThan(parts.map(\.0).joined().count, finding.before.count)
        for width in [CGFloat(280), 410] {
            func render(_ size: DynamicTypeSize) throws -> CGImage {
                let block = TestComparison(finding: finding).frame(width: width).dynamicTypeSize(size)
                return try XCTUnwrap(ImageRenderer(content: block).cgImage)
            }
            let normal = try render(.large)
            let large = try render(.accessibility5)
            XCTAssertEqual(large.width, Int(width))
            XCTAssertGreaterThan(large.height, normal.height)
        }
    }

    func testChangedRowsGrowWithTheirText() throws {
        for width in [CGFloat(340), 680] {
            for size in [DynamicTypeSize.small, .large, .accessibility2] {
                let rows: [DiffLine?] = [
                    .init(id: 0, kind: .removed, text: "old", number: 1),
                    .init(id: 1, kind: .added, text: String(repeating: "変更 👩🏽‍🔧 café ", count: 38), number: 1),
                    .init(id: 2, kind: .context, text: "}", number: 2)
                ]
                func render(_ lines: [DiffLine?]) throws -> NSBitmapImageRep {
                    let block = DiffBlock(lines: lines, pitch: 21, numberWidth: 44, signWidth: 22, minWidth: width)
                        .frame(width: width).background(HG.code).dynamicTypeSize(size)
                    return NSBitmapImageRep(cgImage: try XCTUnwrap(ImageRenderer(content: block).cgImage))
                }
                let image = try render(rows)
                let parts = try rows.map { try render([$0]) }
                XCTAssertGreaterThan(parts[1].pixelsHigh, 63)
                XCTAssertEqual(image.pixelsHigh, parts.map(\.pixelsHigh).reduce(0, +), accuracy: 3)
                var y = 0
                for part in parts {
                    for offset in stride(from: 3, to: part.pixelsHigh - 3, by: 5) {
                        XCTAssertEqual(image.colorAt(x: 2, y: y + offset), part.colorAt(x: 2, y: offset))
                    }
                    y += part.pixelsHigh
                }
                XCTAssertNotEqual(parts[0].colorAt(x: 2, y: 5), parts[1].colorAt(x: 2, y: 5))
                XCTAssertNotEqual(parts[1].colorAt(x: 2, y: 5), parts[2].colorAt(x: 2, y: 5))
            }
        }
    }

    func testPairingModules() throws {
        let rows = try XCTUnwrap(QRCode("https://example.invalid/demo")).modules
        XCTAssertGreaterThanOrEqual(rows.count, 21)
        let marker = ["1111111", "1000001", "1011101", "1011101", "1011101", "1000001", "1111111"]
        for (x, y) in [(0, 0), (rows.count - 7, 0), (0, rows.count - 7)] {
            let corner = rows.dropFirst(y).prefix(7).map { row in
                row.dropFirst(x).prefix(7).map { $0 ? "1" : "0" }.joined()
            }
            XCTAssertEqual(corner, marker)
        }
    }

    func testOpenCheckAction() {
        let fix = Work.Step(.fixChecks, "Fix")
        let actions = ListRowActions.work(.init(next: fix, also: [], note: nil, showsStop: false))
        XCTAssertTrue(SessionRow.hasControls(actions, problem: nil))
        XCTAssertFalse(SessionRow.hasControls(actions, problem: nil, isOpen: true))
        XCTAssertTrue(SessionRow.hasControls(actions, problem: "Busy", isOpen: true))
    }

    private func audit(_ page: AnyView, name: String, width: Int, height: Int, size: DynamicTypeSize, throughPage: Bool = false) {
        let content = page.environment(\.accessibilityEnabled, true)
            .dynamicTypeSize(size)
            .frame(width: CGFloat(width), height: CGFloat(height))
        let host = NSHostingView(rootView: content)
        host.frame = CGRect(x: 0, y: 0, width: width, height: height)
        host.appearance = NSAppearance(named: width == 1440 || size == .accessibility5
            ? .accessibilityHighContrastDarkAqua : .darkAqua)
        let surface = NSWindow(contentRect: host.bounds, styleMask: .borderless, backing: .buffered, defer: true)
        surface.contentView = host
        defer { surface.contentView = nil }
        host.layoutSubtreeIfNeeded()
        XCTAssertFalse(surface.isVisible)
        var seen = Set<ObjectIdentifier>()
        var names: [String] = []
        var targets: [(String, CGRect)] = []
        var scrolls: [(NSScrollView, CGRect)] = []
        func visit(_ item: AnyObject, viewport: CGRect) {
            guard seen.insert(ObjectIdentifier(item)).inserted else { return }
            if let role = item.accessibilityRole?() {
                // AppKit names native scroll bars. Their four arrow parts have no separate text.
                if role == .scrollBar { return }
                if role == .scrollArea, let view = item as? NSScrollView {
                    scrolls.append((view, view.accessibilityFrame().intersection(surface.frame)))
                }
                if [NSAccessibility.Role.button, .checkBox, .radioButton, .popUpButton, .menuButton, .slider,
                    .textField, .link, .disclosureTriangle].contains(role) {
                    // SwiftUI may return an attributed string even for a plain menu title.
                    let label = ["accessibilityLabel", "accessibilityTitle", "accessibilityPlaceholderValue"]
                        .compactMap { key -> String? in
                            guard let object = item as? NSObject, object.responds(to: NSSelectorFromString(key)) else { return nil }
                            let value = object.value(forKey: key)
                            return (value as? NSAttributedString)?.string ?? value as? String
                        }
                        .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }.first { !$0.isEmpty }
                    let key = "\(name) \(size) \(role.rawValue) #\(names.count) after \(names.last ?? "start")"
                    XCTAssertNotNil(label, key)
                    if let label {
                        XCTAssertFalse(["chevron.down", "chevron.right", "ellipsis", "xmark", "plus"].contains(label), key)
                    }
                    if let node = item as? NSAccessibilityElementProtocol {
                        let frame = node.accessibilityFrame()
                        if width == 390 {
                            let target = key + " " + (label ?? "")
                            XCTAssertGreaterThanOrEqual(frame.width, 44, target)
                            XCTAssertGreaterThanOrEqual(frame.height, 44, target)
                            XCTAssertTrue(surface.frame.insetBy(dx: -1, dy: -1).contains(frame), target)
                            // The end of a scroll view can pass behind its fixed footer.
                            let visible = frame.intersection(viewport)
                            XCTAssertFalse(visible.isEmpty, target)
                            for (other, bounds) in targets {
                                XCTAssertFalse(bounds.intersects(visible.insetBy(dx: 0.5, dy: 0.5)), target + " overlaps " + other)
                            }
                            targets.append((target, visible))
                        }
                    }
                    names.append(label ?? "?")
                }
            }
            // AppKit can put native scroller parts in the navigation array.
            // Read the untyped children of embedded views.
            for child in item.accessibilityChildren?() ?? [] { visit(child as AnyObject, viewport: viewport) }
        }
        for node in host.accessibilityChildrenInNavigationOrder() ?? [] { visit(node, viewport: surface.frame) }
        let ordered = targets
        // Hosted scroll views can omit their SwiftUI descendants from accessibilityChildren.
        // Sample the visible content through the same hit test used by assistive technology.
        func sample(_ bounds: CGRect) {
            let pitch: CGFloat = throughPage ? 14 : width == 390 ? 22 : 30
            for y in stride(from: bounds.maxY - pitch / 2, through: bounds.minY, by: -pitch) {
                for x in stride(from: bounds.minX + pitch / 2, through: bounds.maxX, by: pitch) {
                    if let item = host.accessibilityHitTest(CGPoint(x: x, y: y)) {
                        visit(item as AnyObject, viewport: bounds)
                    }
                }
            }
        }
        for (scroll, bounds) in scrolls where !bounds.isEmpty {
            sample(bounds)
            guard throughPage, let document = scroll.documentView else { continue }
            let step = max(1, scroll.contentSize.height * 0.8)
            for y in stride(from: step, to: document.bounds.height, by: step) {
                document.scroll(CGPoint(x: 0, y: y))
                host.layoutSubtreeIfNeeded()
                sample(bounds)
            }
        }
        if ProcessInfo.processInfo.environment["HG_ACCESS_LOG"] != nil {
            print("TREE", name, size, seen.count, names)
        }
        XCTAssertFalse(seen.isEmpty, name)
        if name.hasPrefix("shared/checks/") {
            XCTAssertTrue(names.contains { $0.contains(Copy.Checks.showOutput(CountWords.lines(1))) }, name)
        }
        if name.hasPrefix("questions/") {
            XCTAssertEqual(names.first, Copy.Screen.labelCancel, name)
            XCTAssertEqual(names.count, 2, name)
        }
        if name.hasPrefix("mac/conversation/") || name.hasPrefix("mac/home/") {
            XCTAssertTrue(names.contains(Copy.Speaking.micMode), name)
        }
        if width == 390 {
            for (before, after) in zip(ordered, ordered.dropFirst()) {
                // Screen coordinates start at the bottom left.
                XCTAssertTrue(before.1.midY >= after.1.midY, before.0 + " read before " + after.0)
            }
        }
    }

    func testAccessibility() async throws {
        try await pages(output: nil)
    }

    private struct DetailProbe: View {
        @State private var token = UUID()
        let record: (UUID, CGSize) -> Void

        var body: some View {
            GeometryReader { geometry in
                let _ = record(token, geometry.size)
                Color.clear
            }
        }
    }

    func testResizeKeepsDetail() throws {
        var tokens = Set<UUID>()
        var measured = CGSize.zero
        func sample(_ fit: WindowFit) -> some View {
            ReadingColumns {
                Color.black
            } detail: {
                DetailProbe { token, size in
                    tokens.insert(token)
                    measured = size
                }
            }
            .environment(\.windowFit, fit)
        }
        let host = NSHostingView(rootView: sample(WindowFit()))
        host.sizingOptions = []
        for fit in [
            WindowFit(size: CGSize(width: 466, height: 678)),
            WindowFit(size: CGSize(width: 669, height: 951)),
            WindowFit(size: CGSize(width: 951, height: 669)),
            WindowFit.halfOpen(CGSize(width: 951, height: 669)),
            WindowFit.halfOpen(CGSize(width: 669, height: 951)),
            WindowFit(size: CGSize(width: 669, height: 951), largeText: true),
            WindowFit(size: CGSize(width: 320, height: 568))
        ] {
            host.rootView = sample(fit)
            host.frame = CGRect(origin: .zero, size: fit.size)
            host.layoutSubtreeIfNeeded()
            let width = fit.size.width - (fit.sidebar.map { $0 + fit.gap } ?? 0)
            XCTAssertEqual(measured.width, width, accuracy: 1)
            XCTAssertEqual(tokens.count, 1)
        }
    }

    /// In the shared columns the first line and the rows below it start on the same guide.
    /// Sample the rendered pixels so a second inset inside a heading also trips the test.
    private func checkEdges(_ image: NSBitmapImageRep, page: String, fold: WindowFit?) {
        let hasIndex = ["answer", "changes", "file"].contains(page)
        let start: Int
        let top: Int
        let inset: Int
        if let fold {
            // A list beside the detail, or a keyboard below it, has its own guides.
            let index = hasIndex ? fold.sidebar.map { $0 + fold.gap } : nil
            start = Int(index ?? fold.pageWidth.map { fold.size.width - $0 } ?? 0)
            top = fold.across && !hasIndex && page != "terminal" ? Int(fold.size.height - (fold.below ?? 0)) : 0
            inset = Int(Sized.side) + max(0, (image.pixelsWide - start - Int(ScreenWidth.column)) / 2)
        } else {
            start = 0
            top = 0
            inset = max(Int(Sized.side), (image.pixelsWide - 700) / 2)
        }
        let x = start + inset
        let right = image.pixelsWide - inset
        func hasInk(_ columns: Range<Int>, _ rows: Range<Int>) -> Bool {
            for y in rows {
                for i in columns {
                    if let c = image.colorAt(x: i, y: top + y), c.redComponent > 0.35 { return true }
                }
            }
            return false
        }
        // Any pair of long rules on a column should have the same margins.
        // Short separators and rules inside a card are local to that card.
        var starts = Set<Int>()
        if let bitmap = image.bitmapData, image.bitsPerPixel == 32 {
            let stride = image.bytesPerRow
            for y in 0..<image.pixelsHigh {
                let row = bitmap.advanced(by: y * stride)
                let mid = row[(x + right) / 2 * 4]
                guard mid > 30, mid < 90 else { continue }
                var left = (x + right) / 2
                var end = left
                while left > 0 && row[(left - 1) * 4] == mid { left -= 1 }
                while end < image.pixelsWide && row[end * 4] == mid { end += 1 }
                if abs(start + image.pixelsWide - left - end) <= 2, left >= x, left <= x + Int(Sized.side) {
                    starts.insert(left)
                }
            }
        }
        XCTAssertFalse(starts.contains(x) && starts.contains(x + Int(Sized.side)), "Double margin in \(page)")
        if page == "snippets" {
            XCTAssertTrue(hasInk((x + 85)..<(x + 205), 76..<115), "Snippet title has no visible ink")
        }
        guard ["answer", "changes", "models", "checks"].contains(page) else { return }
        XCTAssertFalse(hasInk(x..<(x + 14), 0..<12), "Clipped heading in \(page)")
        for y in [25..<75, 88..<min(460, image.pixelsHigh - top)] {
            XCTAssertTrue(hasInk(x..<(x + 10), y), "Extra inset in \(page) at \(y)")
        }
        if page == "models", image.pixelsHigh - top > 400 {
            XCTAssertTrue(hasInk((right - 10)..<right, 300..<min(620, image.pixelsHigh - top)), "Size column inset")
        }
    }

    func testBlockOrder() {
        let kinds: [MarkdownBlock.Kind] = [.paragraph("text"), .listItem(indent: 0, marker: "-", text: "one"),
            .table("|a|"), .code(language: "", code: "let a = 1"), .quote("quoted"),
            .paragraph("![square](square.png)"), .displayMath("x"), .heading(level: 1, text: "Title"), .rule]
        for (i, current) in kinds.enumerated() {
            let block = MarkdownBlock(id: i, kind: current)
            XCTAssertEqual(block.gap(after: nil), 0)
            for (j, prior) in kinds.enumerated() {
                let inside = i == j && (i == 1 || i == 4)
                XCTAssertEqual(block.gap(after: prior), inside ? Sized.itemGap : Sized.blockGap)
            }
        }
        XCTAssertGreaterThan(Sized.blockGap, Sized.itemGap)
    }

    func testCloudPages() throws {
        guard let path = ProcessInfo.processInfo.environment["HG_CLOUD_PICTURES"] else { return }
        try Self.registerFonts()
        let app = AppModel(preferences: Preferences(defaults: try TestDefaults.make(in: self)),
                           login: LoginItem(keeper: .init(read: { .off }, add: {}, remove: {}, openSettings: {})))
        app.take([], PendingWork(), archivedCount: 0)
        app.setOverviewForTesting(models: [], agents: [AgentInfo(id: "claude", name: "Claude Code", state: .ready)])
        for phone in [false, true] {
            for scene in ["local-session", "ordinary", "chosen", "changes", "yes", "row", "none", "one", "several"] {
                if phone && (scene == "ordinary" || scene == "local-session") { continue }
                let name = (phone ? "phone-" : "mac-") + scene
                let width: CGFloat = phone ? 375 : scene == "row" ? 300 : 660
                let height: CGFloat = switch scene {
                case "row": 132
                case "ordinary", "chosen", "changes": 226
                case "yes": 480
                default: phone ? 750 : 630
                }
                let page = try Driver.cloudScene(scene, phone: phone, app: app)
                    .padding(.horizontal, scene == "row" ? 16 : 12)
                    .frame(width: width, height: height)
                    .background(HG.background).environment(\.colorScheme, .dark)
                let host = NSHostingView(rootView: page)
                host.appearance = NSAppearance(named: .darkAqua)
                host.frame = CGRect(x: 0, y: 0, width: width, height: height)
                host.layoutSubtreeIfNeeded()
                RunLoop.main.run(until: Date().addingTimeInterval(scene == "yes" ? 0.7 : 0.1))
                host.layoutSubtreeIfNeeded()
                let bitmap = try XCTUnwrap(host.bitmapImageRepForCachingDisplay(in: host.bounds))
                host.cacheDisplay(in: host.bounds, to: bitmap)
                let png = try XCTUnwrap(bitmap.representation(using: .png, properties: [:]))
                try png.write(to: URL(fileURLWithPath: path).appendingPathComponent(name + ".png"))
            }
        }
    }

    func testIconPictures() throws {
        for icon in DeviceIcon.allCases {
            for dark in [false, true] {
                let image = try XCTUnwrap(icon.image(dark: dark), icon.picture(dark: dark))
                XCTAssertEqual(image.width, image.height)
                XCTAssertGreaterThanOrEqual(image.width, 216)
            }
        }
    }

    func testModes() throws {
        guard let destination = ProcessInfo.processInfo.environment["HG_PICTURE_BOOK"] else { return }
        try Self.registerFonts()
        for mode in AgentMode.allCases {
            for width: CGFloat in [320, 440, 540] {
                let mac = width == 540
                let choice = ModeChoice(mode: mode, bypassModes: true, agent: AgentInfo(id: "codex", name: "Codex"),
                                        approvesFiles: .constant(false),
                                        sandbox: .constant(.workspace)) { _ in }
                let page = VStack(alignment: .leading, spacing: 18) {
                    SessionHeading(title: "Delivery dates", mode: mode).type(.bar).lineLimit(1)
                    Rule()
                    if mac {
                        choice.options(close: {}).frame(width: 340)
                        MessageBox(prompt: "Message the agent", text: .constant(""), pictures: .constant([]),
                                   onSend: {}) {
                            choice
                            Text("Codex").type(.macNote).foregroundStyle(HG.muted)
                        } actions: { Text("Send").foregroundStyle(HG.accentText) }
                        .environment(WindowModel())
                    } else {
                        ReachPicker(mode: mode, bypassModes: true) { _ in }
                        VStack(alignment: .leading, spacing: 14) {
                            Text("Message the agent").type(.body).foregroundStyle(HG.dim)
                            HStack(spacing: 16) {
                                PhoneModeLabel(mode: mode)
                                Text("Codex").foregroundStyle(HG.muted)
                                Spacer()
                                Text("Send").foregroundStyle(HG.accentText)
                            }.type(.small)
                        }
                        .padding(14)
                        .background(HG.raised, in: RoundedRectangle(cornerRadius: Space.cardRadius))
                    }
                }
                .padding(20).frame(width: width).background(HG.background).environment(\.colorScheme, .dark)
                let host = NSHostingView(rootView: page)
                host.appearance = NSAppearance(named: .darkAqua)
                host.frame = NSRect(origin: .zero, size: host.fittingSize)
                host.layoutSubtreeIfNeeded()
                let image = try XCTUnwrap(host.bitmapImageRepForCachingDisplay(in: host.bounds))
                host.cacheDisplay(in: host.bounds, to: image)
                XCTAssertEqual(host.bounds.width, width)
                let name = (mac ? "mac" : "phone-\(Int(width))") + "-\(mode.rawValue).png"
                let png = try XCTUnwrap(image.representation(using: .png, properties: [:]))
                try png.write(to: URL(fileURLWithPath: destination).appendingPathComponent(name))
            }
        }
    }

    func testPages() async throws {
        guard let destination = ProcessInfo.processInfo.environment["HG_PICTURE_BOOK"] else { return }
        try Self.registerFonts()
        let library = try XCTUnwrap(ProcessInfo.processInfo.environment["HG_BOOK_LIBRARY"])
        Self.drawHoles(with: library)
        defer {
            BlackHoleView.bookPicture = nil
            BlackHoleView.bookLibrary = nil
        }

        let folder = URL(fileURLWithPath: destination)
        try checkShader(in: folder)
        try await pages(output: folder)
        try await swarmComposer(in: folder)
    }

    private func swarmComposer(in folder: URL) async throws {
        let app = AppModel(preferences: Preferences(defaults: try TestDefaults.make(in: self)),
                           login: LoginItem(keeper: .init(read: { .off }, add: {}, remove: {}, openSettings: {})))
        let worker = Worker(agentID: "codex", modelID: "gpt-6.3-astra")
        let lead = HelperSelection.Lead(worker: worker, effort: .max, mode: .auto)
        let model = AgentInfo.Model(id: worker.modelID, name: "GPT-6.3-Astra", efforts: [.high, .max])
        app.setOverviewForTesting(models: [], agents: [.init(id: worker.agentID, name: "Codex", models: [model])])
        let token = try XCTUnwrap(lead.token)
        let task = "Check the fare calculation.\n1: [Distance] Check negative miles.\n2: [Riders] Check rider counts.\n3 after 1, 2: [Verification] Run both sets of tests."
        let draft = HelperSelection.planned(HelperSelection.choosing(3, effort: .max, in: token + " " + task), .copies)
        for width: CGFloat in [410, 630] {
            let box = MessageBox(prompt: "Message the agent", text: .constant(draft), pictures: .constant([]),
                                 folder: "/example/shuttle", helperLead: lead, onSend: {}) {
                Text("Auto").type(.small)
                Text("GPT-6.3-Astra, Max").type(.small).lineLimit(1)
            } actions: { SendButton(isFilled: true) {} }
                .environment(app).environment(WindowModel())
                .frame(width: width).padding(18).background(HG.background).environment(\.colorScheme, .dark)
            let host = NSHostingView(rootView: box)
            host.appearance = NSAppearance(named: .darkAqua)
            host.frame = NSRect(origin: .zero, size: host.fittingSize)
            // AppKit publishes the editable field's measured line height on the next main pass.
            host.layoutSubtreeIfNeeded()
            try await Task.sleep(for: .milliseconds(80))
            host.frame = NSRect(origin: .zero, size: host.fittingSize)
            host.layoutSubtreeIfNeeded()
            let image = try XCTUnwrap(host.bitmapImageRepForCachingDisplay(in: host.bounds))
            host.cacheDisplay(in: host.bounds, to: image)
            let png = try XCTUnwrap(image.representation(using: .png, properties: [:]))
            try png.write(to: folder.appendingPathComponent("swarm-composer-\(Int(width)).png"))
        }
    }

    static func drawHoles(with library: String) {
        BlackHoleView.bookLibrary = ShaderLibrary(url: URL(fileURLWithPath: library))
        BlackHoleView.bookPicture = { shader, size in
            let renderer = ImageRenderer(content: Rectangle().fill(.black)
                .frame(width: size, height: size).colorEffect(shader))
            guard let image = renderer.cgImage else {
                XCTFail("No shader image")
                return Image(systemName: "xmark")
            }
            return Image(decorative: image, scale: 1)
        }
    }

    static func registerFonts() throws {
        let root = URL(fileURLWithPath: FileManager.default.currentDirectoryPath)
        for name in ["Geist-Regular", "GeistMono-Regular", "Newsreader-Regular", "Newsreader-Italic"] {
            let url = root.appendingPathComponent("shared/Fonts/\(name).ttf")
            let font = try XCTUnwrap(CGFont(try XCTUnwrap(CGDataProvider(url: url as CFURL))))
            let postscript = try XCTUnwrap(font.postScriptName) as String
            CTFontManagerRegisterFontsForURL(url as CFURL, .process, nil)
            XCTAssertEqual(NSFont(name: postscript, size: 16)?.fontName, postscript)
        }
    }

    func testDuoPages() async throws {
        guard let destination = ProcessInfo.processInfo.environment["HG_PICTURE_BOOK"] else { return }
        try Self.registerFonts()
        try await pages(output: nil, duo: true)
        try await pages(output: URL(fileURLWithPath: destination), duo: true)
    }

    private func pages(output: URL?, duo: Bool = false) async throws {
        let palette = Palette()
        for foreground in [palette.ink, palette.dim, palette.muted, palette.accentText, palette.bad] {
            for surface in [palette.background, palette.raised] {
                XCTAssertGreaterThanOrEqual(foreground.contrast(with: surface), 4.5)
            }
        }
        XCTAssertGreaterThanOrEqual(palette.onAccent.contrast(with: palette.accent), 4.5)
        let defaults = try TestDefaults.make(in: self)
        let app = AppModel(preferences: Preferences(defaults: defaults), login: LoginItem(keeper:
            LoginItem.Keeper(read: { .off }, add: {}, remove: {}, openSettings: {})))
        let client = APIClient(config: ConnectionConfig(macName: "Studio", lanURL: "http://127.0.0.1:1", token: "test"))
        app.setClientForTesting(client)
        let rows = [
            ("Harbor", "Delivery dates across time zones", "needs_you", "checks_failed", "One check failed"),
            ("Harbor", "Track returned parcels", "working", "writing", "Editing Returns.swift"),
            ("Windward", "Fix the chart legend on compact screens", "ready", "checked", "32 checks passed"),
            ("Field Notes", "Import historic station records", "needs_you", "clash", "Changes overlap in Import.swift"),
            ("Windward", "Forecast accuracy by region", "done", "in_main", "Merged into main"),
            ("Field Notes", "Compare hourly measurements", "working", "checking", "Running tests"),
            ("Harbor", "Export a customs manifest", "ready", "changed", "3 files changed"),
            ("Windward", "Rename weather stations", "done", "answered", "Answered"),
            ("Field Notes", "Redraw the map when zooming", "ready", "unchecked", "Not checked yet")
        ]
        var sessions: [SessionSummary] = []
        for (index, row) in rows.enumerated() {
            let base = #"{"id":"\#(index)","title":"\#(row.1)","workspace_path":"/example/\#(row.0)","model_id":"local","created_at":"2026-12-25T12:00:00Z","updated_at":"2026-12-25T19:00:00Z","message_count":12,"agent_mode":"agent","sandbox_policy":"workspace","auto_approve":false,"reasoning_effort":"medium","context_length":32768,"plan_steps":[]}"#
            var session = try JSONDecoder().decode(SessionSummary.self, from: Data(base.utf8))
            let status = #"{"state":"\#(row.2)","why":"\#(row.3)","line":"\#(row.4)"}"#
            session.work = try JSONDecoder().decode(Work.self, from: Data(status.utf8))
            sessions.append(session)
        }
        let failed = try JSONDecoder().decode(Work.self, from: Data(#"{"state":"needs_you","why":"checks_failed","line":"One check failed","checks":{"state":"failed","name":"DeliveryTests","passed":83,"failed":1,"first_failure":"Expected Friday in Boise, got Saturday"},"next":{"do":"fix_checks","title":"Fix the failed check"}}"#.utf8))
        sessions[0].work = failed
        let plan = [PlanStep(title: "Find the local cutoff", status: .done),
                    PlanStep(title: "Adjust the calculation", status: .done), PlanStep(title: "Verify weekend delivery")]
        sessions[0].planSteps = plan
        app.preferences.listOrder = .project
        app.setOverviewForTesting(models: [], agents: [
            AgentInfo(id: "claude", name: "Claude Code", state: .ready, models: [.init(id: "sonnet", name: "Sonnet 5.6")]),
            AgentInfo(id: "codex", name: "Codex", state: .ready)
        ])
        app.take(sessions, PendingWork(), archivedCount: 0)
        let window = WindowModel()
        window.show("0")
        let c = try XCTUnwrap(app.conversation("0"))
        let keymap = KeymapStore(fileURL: URL(fileURLWithPath: "/example/keybindings.json"), loadImmediately: false)
        let checks = ChecksWork(socket: c.socket, client: RecordedChecks())
        await checks.look()
        let answer = """
        I compared three destinations for an order placed just before midnight.

        | Destination | Before | After |
        | --- | --- | --- |
        | Boise | Saturday | Friday |
        | London | Friday | Friday |
        | Sydney | Monday | Monday |

        The cutoff now follows the **destination's calendar**.

        ```swift
        var local = Calendar.current
        local.timeZone = destination
        let day = local.startOfDay(for: date)
        ```

        One weekend case still fails in DeliveryTests.
        """
        let questions = ["Where do we calculate arrival dates?", "What happens near midnight?", "Test all three cities.",
                         "Show me the local cutoff.", "Compare the weekend cases.", "Change it and run the checks."]
        let replies = ["Shipping/Delivery.swift calculates dates in deliveryDay.", "The cutoff uses the Mac's time zone.",
                       "Boise is a day late. London and Sydney pass.", "The cutoff is 5 PM in the destination city.",
                       "A parcel shipped on Friday can slip to Saturday.", answer]
        let readme = output != nil && ProcessInfo.processInfo.environment["HG_README"] != nil
        if readme {
            c.socket.messages = [
                ChatMessage(id: "q", sessionID: "0", role: .user,
                            content: "Use the destination’s time zone for delivery dates. Test all three cities."),
                ChatMessage(id: "a", sessionID: "0", role: .assistant, content: answer)
            ]
        }
        for (index, question) in questions.enumerated() where !readme {
            c.socket.messages.append(ChatMessage(id: "q\(index)", sessionID: "0", role: .user, content: question))
            c.socket.messages.append(ChatMessage(id: "a\(index)", sessionID: "0", role: .assistant, content: replies[index]))
        }
        let steps = [TranscriptStep(id: "read", tools: [ToolCallItem(id: "file", name: "read_file",
            argumentsJSON: #"{"path":"Shipping/Delivery.swift"}"#, status: .completed, diffPreview: nil, output: "Calendar.current")]),
            TranscriptStep(id: "test", tools: [ToolCallItem(id: "run", name: "run_command",
            argumentsJSON: #"{"command":"swift test"}"#, status: .error, diffPreview: nil, output: "One test failed")])]
        let diff = FileDiff("""
        @@ -24,3 +24,4 @@
         func deliveryDay(_ date: Date) -> Date {
        -    let local = Calendar.current
        +    var local = Calendar.current
        +    local.timeZone = destination
             return local.startOfDay(for: date)
        @@ -56,3 +57,3 @@
         func cutoff() -> Int {
        -    return 18
        +    return 17
         }
        """ + "\n")
        let conflict = ClashWords.Place(id: 1, above: [], below: [],
            base: [DiffLine(id: 1, kind: .removed, text: "return 18", number: 57)],
            ours: .init(lines: [DiffLine(id: 2, kind: .added, text: "return 17", number: 57)], words: nil),
            theirs: .init(lines: [DiffLine(id: 3, kind: .added, text: "return 16", number: 57)], words: nil))
        let limits = PlanLimits(agents: [
            AgentInfo(id: "codex", name: "Codex", usage: [.init(name: "5 hours", used: 0.42, resetsAt: nil), .init(name: "Week", used: 0.8, resetsAt: nil)]),
            AgentInfo(id: "claude", name: "Claude Code", usage: [.init(name: "Week", used: 0.92, resetsAt: nil)])
        ], now: Date())
        let models = [ModelInfo(id: "bay", displayName: "Bay 8B", sizeBytes: 5_000_000_000, fitsInMemory: true),
                      ModelInfo(id: "cape", displayName: "Cape Vision 12B", sizeBytes: 8_000_000_000, isVision: true, fitsInMemory: true),
                      ModelInfo(id: "sea", displayName: "Open Sea 72B", sizeBytes: 42_000_000_000, fitsInMemory: false)]
        app.setOverviewForTesting(models: models, agents: [AgentInfo(id: "codex", name: "Codex")])
        func panel<Body: View>(@ViewBuilder _ content: () -> Body) -> AnyView {
            AnyView(VStack(alignment: .leading, spacing: 16, content: content)
                .frame(maxWidth: 700, alignment: .leading).pageMargins().padding(.vertical, Sized.side)
                .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .top))
        }
        var shared: [(String, AnyView)] = [
            ("answer", panel {
                WorkHead(title: questions.last!)
                StepList(steps: steps)
                MessageText(text: answer)
            }),
            ("suggestion", panel {
                SuggestionLine(text: "Continue with: Verify weekend delivery") {}
                SuggestionLine(text: "Please clarify this question: Should parcels that leave on a Friday evening arrive on Monday or on Saturday?") {}
                QueuedMessage(text: "Also check the holiday calendar.", place: Copy.Screen.labelNextInQueue, canChange: true, onChange: { _, _ in true }, onRemove: {})
                QueuedMessage(text: "Then_a_very_long_word_without_any_space_in_it_at_all_that_has_to_break_somewhere.", pictureCount: 3, place: Copy.Screen.labelNextInQueue, canChange: true, onChange: { _, _ in true }, onRemove: {})
            }),
            ("icons", panel { AppIconRow() }),
            ("changes", panel {
                WorkHead(title: "Harbor", note: "Two changes")
                DiffView(path: "Shipping/Delivery.swift", diff: diff)
                WorkHead(title: "Another change on main")
                ClashPlace(place: conflict, ourName: "Delivery dates", otherName: "main")
            }),
            ("checks", panel {
                WorkHead(title: rows[0].1)
                PlanStrip(progress: PlanProgress(steps: plan, focus: nil, isWorking: false)!)
                ChecksView(checks: checks, work: failed, project: "Harbor", path: sessions[0].workspacePath, onStep: { _ in })
            }),
            ("models", panel {
                WorkHead(title: "Plan limits")
                PlanLimitsTable(limits: limits, text: .body, note: .label, isNarrow: true)
                WorkHead(title: "Local models")
                ForEach(models, id: \.id) { model in ModelListRow(model: model, onOpen: {}, onOffer: { _ in }) }
            })
        ]
        for danger in [true, false] {
            let facts = Sure(title: danger ? "Discard these changes?" : "Merge into main?",
                action: danger ? "Discard" : "Merge", facts: ["Harbor", rows[0].1, "2 files, 13 additions and 4 deletions"],
                undo: danger ? "This cannot be undone." : "You can undo this merge.",
                reversible: !danger, destructive: danger, warning: danger ? "One check failed." : nil)
            let prompt = SurePrompt(facts)
            await prompt.arm()
            shared.append((danger ? "discard" : "merge", AnyView(SureSheet(prompt: prompt).frame(maxWidth: 480))))
        }
        var desktop = [("conversation", AnyView(MainWindow(window: window))),
                       ("home", AnyView(MainWindow(window: WindowModel()))),
                       ("welcome", AnyView(WelcomeView(onDone: { _ in })))]
        for page in [SettingsPage.general, .colors, .keyboard] {
            let store = try TestDefaults.make(in: self)
            store.set(page.rawValue, forKey: SettingsPage.key)
            desktop.append((page.rawValue, AnyView(SettingsView().defaultAppStorage(store))))
        }
        func helperCall(_ id: String, _ arguments: String, _ status: ToolCallStatus, parent: String? = nil, output: String? = nil) -> ToolCallItem {
            var call = ToolCallItem(id: id, name: "helper", argumentsJSON: arguments, status: status, diffPreview: nil, output: output)
            call.parentCallID = parent
            return call
        }
        var together = ChatMessage(id: "together", sessionID: "0", role: .assistant, content: "")
        together.toolCalls = [
            helperCall("swarm", #"{"kind":"swarm","swarm_action":"add","agent":"tests","provider":"codex","swarm_title":"Weekend delivery","swarm_workers":[{"name":"tests-1","task":"Test parcels that leave on a Friday evening"},{"name":"tests-2","task":"Test the public holidays of every country"}]}"#, .running),
            helperCall("look", #"{"agent":"Claude Code","provider":"claude","model":"sonnet","model_name":"Sonnet 5.6","task":"Find every place that counts delivery days and say which calendar it uses."}"#, .completed, output: "Three places. Two of them use the calendar of the Mac."),
            helperCall("more", #"{"agent":"Claude Code","model_name":"Sonnet 5.6","task":"Check the order confirmation emails too."}"#, .completed, parent: "look", output: "They use the same delivery calendar."),
            helperCall("words", #"{"agent":"Words","provider":"antigravity","task":"Write the note for customers."}"#, .running)
        ]
        func agentsPanel(_ chosen: String?) -> AgentsPanelView {
            AgentsPanelView(messages: [together], parentAgentID: "claude", parentIsActive: true, parentSocket: c.socket, client: nil,
                            selectedID: .constant(chosen), onOpenInMain: { _ in })
        }
        desktop.append(("agents", AnyView(HStack(spacing: 0) {
            agentsPanel(nil).frame(width: 420)
            Divider()
            agentsPanel("look").frame(width: 420)
            Spacer(minLength: 0)
        }.frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading))))
        // Sample of a handoff from implementation to a test writer in a separate copy.
        together.toolCalls = [
            helperCall("owner", #"{"team_id":"fares","owner":1,"session":"one","provider":"claude","agent":"Claude Code","model_name":"Sonnet 5.6","phase":"Reviewed","read_only":false,"assignment":"Reject negative miles. Keep nonnegative fares unchanged.","files":["fare.py"],"exchange":["Sonnet 5.6 → GPT-6.3-Astra   Negative distances raise ValueError, including fractions.","GPT-6.3-Astra → Sonnet 5.6   Can you confirm zero still costs 5?"],"review":"Confirmed. Zero costs 5 and two miles cost 11.","combined":"review","decision":"Combined for review. Original unchanged."}"#, .completed),
            helperCall("tests", #"{"team_id":"fares","owner":2,"after":[1],"session":"two","provider":"codex","agent":"Codex","model_name":"GPT-6.3-Astra","phase":"Reviewed","read_only":false,"assignment":"Check zero, positive and negative fares against the updated function.","files":["test_fare.py"],"exchange":["Sonnet 5.6 → GPT-6.3-Astra   Negative distances raise ValueError, including fractions.","GPT-6.3-Astra → Sonnet 5.6   Can you confirm zero still costs 5?"],"review":"The implementation matches the agreed contract.","contribution":"All four assertions passed.","combined":"review","decision":"Combined for review. Original unchanged."}"#, .completed)
        ]
        // Local review can replay sanitized helper arguments from an actual team.
        if let path = ProcessInfo.processInfo.environment["HG_TEAM_SAMPLE"] {
            let sample = try Data(contentsOf: URL(fileURLWithPath: path))
            let rows = try XCTUnwrap(JSONSerialization.jsonObject(with: sample) as? [[String: Any]])
            together.toolCalls = try rows.enumerated().map { index, row in
                let data = try JSONSerialization.data(withJSONObject: row)
                let id = index == 0 ? "owner" : index == 1 ? "tests" : "member-\(index + 1)"
                let running = (row["decision"] as? String ?? "").isEmpty
                return helperCall(id, String(decoding: data, as: UTF8.self), running ? .running : .completed)
            }
        }
        desktop.append(("team", AnyView(HStack(spacing: 0) {
            agentsPanel(nil).frame(width: 420)
            Divider()
            agentsPanel("tests").frame(width: 420)
            Spacer(minLength: 0)
        }.frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading))))
        // All three agents can use the same model. A message is stored on both endpoints.
        func teamSample(readOnly: Bool, done: Bool) throws -> [ToolCallItem] {
            let assignments = readOnly ? [
                "Trace how the receipt calculates sales tax.",
                "Check how the tests cover half cents.",
                "Compare the receipt and export totals."
            ] : [
                "Reject negative distances in fare.py.",
                "Verify the fare at zero and at both sides of the boundary.",
                "Check the command output after the tests pass."
            ]
            let results = readOnly ? [
                "Each receipt rounds at the end.", "One line can round down by a cent.", "The export rounds each line."
            ] : [
                "Negative trips now raise ValueError.", "All 9 fare checks passed.", "The receipt still shows $5 at zero miles."
            ]
            let texts = readOnly ? ["The export rounds before adding tax.", "That can change the total by one cent."] :
                ["Negative fractions now raise ValueError.", "I’ll check both sides of zero."]
            let messages: [[String: Any]] = [
                ["seq": 1, "from": 1, "to": 2, "kind": "note", "text": texts[0]],
                ["seq": 2, "from": 2, "to": 1, "kind": readOnly ? "challenge" : "note", "text": texts[1]]
            ]
            return try (1...3).map { owner in
                let phase = done ? "Reviewed" : ["Ready", "Working", "Waiting"][owner - 1]
                var row: [String: Any] = [
                    "team_id": "receipt", "team_size": 3, "owner": owner,
                    "role": ["Implementation", "Tests", "Integration"][owner - 1],
                    "provider": "codex", "agent": "Codex", "model_name": "GPT-6.3-Astra", "effort": "max",
                    "read_only": readOnly || done, "separate_copy": !readOnly, "phase": phase,
                    "after": readOnly || owner == 1 ? [] : [owner - 1], "assignment": assignments[owner - 1],
                    "messages": owner == 3 ? [] : messages,
                ]
                if phase != "Waiting" { row["session"] = "seat-\(owner)" }
                if done || owner == 1 {
                    row["contribution"] = results[owner - 1]
                    row["reported"] = ["gpt-6.3-astra"]
                    row["tokens_in"] = 7540
                    row["tokens_out"] = 430
                    if !readOnly && owner < 3 { row["files"] = [owner == 1 ? "fare.py" : "test_fare.py"] }
                }
                if done {
                    row["review"] = readOnly ? texts[1] : "Confirmed the original fares are unchanged for valid trips."
                    row["decision"] = readOnly ? "The agents disagree. Check how each total is rounded." : "Combined for review. Original unchanged."
                    if !readOnly { row["combined"] = "review" }
                }
                let data = try JSONSerialization.data(withJSONObject: row)
                return helperCall("member-\(owner)", String(decoding: data, as: UTF8.self), done ? .completed : .running)
            }
        }
        for (name, readOnly, done) in [("team-active", false, false), ("team-review", true, true), ("team-complete", false, true)] {
            together.toolCalls = try teamSample(readOnly: readOnly, done: done)
            desktop.append((name, AnyView(HStack(spacing: 0) {
                agentsPanel(nil).frame(width: 316)
                Divider()
                agentsPanel(done ? "member-2" : nil).frame(width: 445)
                Spacer(minLength: 0)
            }.frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading))))
        }
        typealias Page = (String, AnyView)
        let long = "Reconcile delivery windows for international orders across time zones and holiday calendars"
        let codex = AgentInfo(id: "codex", name: "Codex")
        let claude = AgentInfo(id: "claude", name: "Claude Code", state: .signedOut, command: "claude auth login")
        func example(_ items: [SessionSummary], _ agents: [AgentInfo], _ models: [ModelInfo] = []) throws -> AppModel {
            let settings = try TestDefaults.make(in: self)
            let model = AppModel(preferences: Preferences(defaults: settings), login: LoginItem(keeper:
                LoginItem.Keeper(read: { .off }, add: {}, remove: {}, openSettings: {})))
            model.setClientForTesting(client)
            model.take(items, PendingWork(), archivedCount: 0)
            model.setOverviewForTesting(models: models, agents: agents)
            return model
        }
        var confirmations: [Page] = []
        let actions = [
            ("delete", "Delete the project copy?", "Delete", "Uncommitted edits will be lost."),
            ("restore", "Restore Friday’s checkpoint?", "Restore", "Replaces edits in 14 files."),
            ("access", "Give access to Harbor?", "Give access", "The guest can read the conversation."),
            ("night", "End tonight’s run?", "End run", "Two tasks are still running."),
            ("install", "Install the formatting tool?", "Install", "Runs the installer on this Mac."),
            ("undo", "Undo selected changes?", "Undo changes", "Reverts 3 parts in 2 files.")
        ]
        for (name, title, action, note) in actions {
            let irreversible = name == "delete"
            let facts = Sure(title: title, action: action, facts: ["Harbor", long, note],
                             undo: irreversible ? "This cannot be undone." : "You can reverse this later.",
                             reversible: !irreversible, destructive: irreversible)
            let prompt = SurePrompt(facts)
            await prompt.arm()
            confirmations.append((name, AnyView(SureSheet(prompt: prompt, submit: {}))))
        }
        let space = ProjectSpace(copyCount: 4, totalBytes: 9200000000, clearableBytes: 3500000000, folders: [
            .init(copy: "Harbor", path: ".build", bytes: 3500000000, safe: true),
            .init(copy: long, path: "Sources/International/Delivery", bytes: 2200000000)
        ])
        let tools: [Page] = [
            ("space", panel { ProjectSpaceSection(state: .init(space: space), onClearCaches: {}) }),
            ("snippets", panel {
                ComposerReferences(client: client, session: sessions[0], examples: [
                    .init(kind: "Command", title: "/plan", text: "/plan"),
                    .init(kind: "Snippet", title: "Review changes", text: long, isSnippet: true),
                    .init(kind: "Snippet", title: "Verify the weekend schedule", text: "Check it", isSnippet: true)
                ])
            }),
            ("login", panel {
                AgentSetup(agent: claude, signIn: { nil }, stop: { nil }, lookAgain: {})
            })
        ]
        let paired = try example([], [codex])
        paired.setPhonesForTesting([PairedPhone(id: "demo", name: "iPhone", connected: true, route: "lan")])
        let pairing: [Page] = [
            ("pair", AnyView(PairView(example: .example(.mac)))),
            ("scan", AnyView(PairView(example: .example(.phone)))),
            ("paired", AnyView(PairView(example: .example(.phone, arrived: paired.phones.first),
                                        offersLogin: true).environment(paired)))
        ]
        app.setWorkersForTesting(nil, support: .supported)
        let group = GroupSummary(id: "draft", title: "Weekend deliveries", parts: [
            .init(id: "dates", title: "Calculate local dates", agentID: "codex", touches: ["Shipping/Delivery.swift"]),
            .init(id: "tests", title: long, agentID: "codex", touches: ["Tests/DeliveryTests.swift"], after: ["dates"])
        ])
        let workers: [Page] = [
            ("guest", AnyView(GuestShareSheet(session: sessions[0]))),
            ("race", AnyView(StartRaceSheet(projectPath: sessions[0].workspacePath, initialPrompt: long,
                                            isGitRepo: true, onStarted: { _ in }))),
            ("split", panel { PlanGroupSection(session: sessions[0], example: group) }),
            ("handover", panel {
                WorkHead(title: sessions[0].title)
                HandOverLine(message: c.socket.messages[0], asked: Asked(step: Asked.handOver),
                             handover: .init(fromAgent: "claude", toAgent: "codex", keptAttempts: 2),
                             isLatest: true, agents: [claude, codex])
            })
        ]
        var starts: [Page] = []
        let scenarios: [(String, [AgentInfo], [ModelInfo])] = [
            ("empty", [], []), ("codex", [codex], []), ("signed-out", [claude], []), ("oversize", [], [models[2]])
        ]
        for (name, agents, available) in scenarios {
            let demo = try example([], agents, available)
            demo.setOffersForTesting()
            demo.setClientForTesting(nil)
            starts.append((name, AnyView(MainWindow(window: WindowModel()).environment(demo))))
        }
        var states: [Page] = []
        for (why, line, action, title) in [
            ("failed", "The build stopped after a compiler error.", "retry", "Try again"),
            ("limit", "Claude Code reached its weekly limit.", "switch", "Use Codex"),
            ("lost", "Connection lost during the check.", "retry", "Try again"),
            ("scale", "4,000 files changed", "commit", "Commit")
        ] {
            let count = why == "scale" ? 300 : 1
            var items: [SessionSummary] = []
            for index in 0..<count {
                var object = try XCTUnwrap(JSONSerialization.jsonObject(with: JSONEncoder().encode(sessions[1])) as? [String: Any])
                object["id"] = "s\(index)"
                var session = try JSONDecoder().decode(SessionSummary.self, from: JSONSerialization.data(withJSONObject: object))
                session.title = count == 1 ? rows[0].1 : "\(index) " + long
                if count > 1 { session.workspacePath = "/example/" + long }
                items.append(session)
            }
            var work = failed
            work.why = why == "scale" ? "changed" : why
            work.line = line
            work.checks = nil
            work.next = Work.Step(try XCTUnwrap(Work.Action(rawValue: action)), title, agentID: why == "limit" ? "codex" : nil)
            items[0].work = work
            let demo = try example(items, [codex])
            let main = WindowModel()
            main.show("s0")
            let chat = try XCTUnwrap(demo.conversation("s0"))
            chat.socket.messages = [ChatMessage(id: "question", sessionID: "s0", role: .user, content: long)]
            if why == "lost" { demo.setConnectedForTesting(false) }
            if why == "scale" {
                let files = (1...4000).map { ChangedFileItem(path: "Shipping/Region-\($0)/InternationalDeliveryCalendar.swift",
                                                            status: "M", diff: "@@ -1 +1 @@\n-18\n+17\n") }
                chat.setChangesForTesting(.init(isGitRepo: true, branch: "weekend", files: files))
                main.open(.changes)
            }
            states.append((why, AnyView(MainWindow(window: main).environment(demo))))
        }
        // The one round button: stop while nothing is written, then the message waits for its turn.
        for (name, draft) in [("working", ""), ("steering", "Use the harbor’s own calendar for returns")] {
            let demo = try example([sessions[1]], [codex])
            let main = WindowModel()
            main.show("1")
            let chat = try XCTUnwrap(demo.conversation("1"))
            chat.socket.messages = [ChatMessage(id: "question", sessionID: "1", role: .user, content: rows[1].1)]
            chat.socket.setConnectedForTesting()
            chat.socket.handleIncomingData(Data(#"{"type":"status","state":"streaming","detail":"Editing Returns.swift"}"#.utf8))
            chat.draft = draft
            states.append((name, AnyView(MainWindow(window: main).environment(demo))))
        }
        if readme, let output {
            let pair = HStack(spacing: 32) {
                shared.first { $0.0 == "checks" }?.1.frame(width: 390, height: 760)
                    .background(HG.background).clipShape(RoundedRectangle(cornerRadius: 36))
                    .overlay(RoundedRectangle(cornerRadius: 36).stroke(.gray, lineWidth: 2))
                VStack(alignment: .leading, spacing: 24) {
                    Text("Harbor  %  hyg \"Where is the cutoff?\"").foregroundStyle(HG.accentText)
                    Text("Shipping/Delivery.swift uses the Mac’s calendar.\nNear midnight that can be a day off in Boise.")
                    Text("Harbor  %  hyg go \"Use the destination time zone.\"").foregroundStyle(HG.accentText)
                    Text("I changed deliveryDay and ran the checks.\nOne weekend case still fails in DeliveryTests.")
                    Text("Harbor  %  git diff -- Shipping/Delivery.swift").foregroundStyle(HG.accentText)
                    VStack(alignment: .leading) {
                        Text("  func deliveryDay(_ date: Date) -> Date {")
                        Text("-    let local = Calendar.current").foregroundStyle(.red)
                        Text("+    var local = Calendar.current\n+    local.timeZone = destination").foregroundStyle(.green)
                        Text("     return local.startOfDay(for: date)")
                    }
                }
                .font(.system(size: 17, design: .monospaced)).padding(26)
                .frame(maxWidth: .infinity, alignment: .leading).background(HG.background, in: RoundedRectangle(cornerRadius: 16))
            }.padding(28)
            for (name, view, width, height) in [("mac", desktop[0].1, 1200, 800), ("phone", AnyView(pair), 1140, 820)] {
                let content = view.environment(app).environment(window).environment(keymap)
                    .defaultAppStorage(defaults).environment(\.colorScheme, .dark)
                    .frame(width: CGFloat(width), height: CGFloat(height)).background(Color(white: 0.1))
                let host = NSHostingView(rootView: content)
                host.appearance = NSAppearance(named: .darkAqua)
                host.frame = NSRect(x: 0, y: 0, width: width, height: height)
                host.layoutSubtreeIfNeeded()
                let rep = try XCTUnwrap(NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: width * 2,
                    pixelsHigh: height * 2, bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true,
                    isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0))
                rep.size = host.bounds.size
                host.cacheDisplay(in: host.bounds, to: rep)
                let data = try XCTUnwrap(rep.representation(using: .png, properties: [:]))
                try data.write(to: output.appendingPathComponent(name + ".png"))
            }
            return
        }
        let variant = ProcessInfo.processInfo.environment["HG_BOOK_VARIANT"]
        let light = variant == "light"
        // HG_BOOK_SCALE=2 shows small things as sharp as on a Retina display.
        let detail = max(1, Int(ProcessInfo.processInfo.environment["HG_BOOK_SCALE"] ?? "") ?? 1)
        let look = CodeLook.of("Delivery.swift", palette)
        let file = FileText("func cutoff() -> Int {\n    return 17\n}\n", language: nil, look: look)
        let files = OpenFiles(MadeUpFiles.example, MadeUpEnv.example) { _ in look }
        await files.tree(.session("0")).load()
        let tabs = (1...6).map { TerminalTab(id: String($0), title: "Tests \($0)", status: .exited, exitCode: 1) }
        let terminal = TerminalDrawerState(tabs: TerminalTabs(tabs: tabs, selectedID: "6"),
            output: Data("$ swift test\r\nDeliveryTests.testFridayCutoff failed\r\nExpected Friday, got Saturday".utf8))
        let preview = PreviewController(sessionID: "0", projectPath: sessions[0].workspacePath,
            previewHelper: client, macAppClient: LivePreviewMacAppClient(apiClient: client, macAppSecret: nil))
        let finished: [Page] = [
            ("files", AnyView(FileList(files: files, place: .session("0"), folder: sessions[0].workspacePath))),
            ("editor", AnyView(CodeView(file: file, look: look))),
            ("preview", AnyView(PreviewPage(proofContent: { _ in EmptyView() }, conversation: c,
                socket: c.socket, session: sessions[0], injectedController: preview))),
            ("drawer", AnyView(TerminalDrawer(state: terminal, onSelectTab: { _ in }, onNewTab: {},
                onCloseTab: { _ in }, onStartShell: {}, onAskAbout: {}, onDismissDrawer: {},
                onInput: { _ in }, onResize: { _, _ in })))
        ]
        let reading: [Page] = [
            ("file", AnyView(CodeView(file: file, look: look))),
            ("terminal", panel {
                WorkHead(title: "Terminal")
                Text("$ swift test\nDeliveryTests.testFridayCutoff failed\nExpected Friday, got Saturday\n$ ").type(.mono)
            }),
            ("sessions", panel {
                ForEach(sessions) { session in
                    WorkHead(title: session.title, note: session.work?.line)
                }
            })
        ]
        let sizes = duo ? [
            ("outer", 466, 678), ("outer-wide", 678, 466), ("inner", 669, 951),
            ("inner-wide", 951, 669), ("bent", 951, 669), ("bent-tall", 669, 951)
        ] : [("320", 320, 690), ("390", 390, 844), ("820", 820, 640), ("1000", 1000, 640), ("1440", 1440, 900)]
        for (label, width, height) in sizes {
            let size = CGSize(width: width, height: height)
            let fit = label.hasPrefix("bent") ? WindowFit.halfOpen(size) : WindowFit(size: size)
            var groups = [("shared", shared), ("questions", confirmations), ("tools", tools)]
            if !duo, output != nil { groups.append(("finished", finished)) }
            if duo { groups.append(("reading", reading)) }
            if !duo && width > 700 {
                groups += [("mac", desktop), ("pairing", pairing), ("workers", workers), ("starts", starts), ("states", states)]
            }
            func scene(_ name: String, _ page: AnyView, large: Bool = false) -> AnyView {
                var layout = fit
                layout.largeText = large
                return duo ? AnyView(PhoneSample(page: page, title: name, sessions: sessions)
                        .modifier(FoldPage(columns: ["answer", "changes", "file"].contains(name)))
                        .environment(\.windowFit, layout)) : page
            }
            for (group, pages) in groups {
                guard let output else {
                    let sizes: [DynamicTypeSize] = duo ? [.accessibility5] : width < 700 ? [.accessibility3, .accessibility4, .accessibility5] : [.large]
                    for (name, page) in pages {
                        for size in sizes {
                            let content = scene(name, page, large: size.isAccessibilitySize).environment(app).environment(window).environment(keymap)
                                .defaultAppStorage(defaults).environment(\.colorScheme, .dark)
                            await withCheckedContinuation { done in
                                DispatchQueue.main.async {
                                    self.audit(AnyView(content), name: "\(group)/\(name)/\(label)",
                                               width: width, height: height, size: size, throughPage: duo)
                                    done.resume()
                                }
                            }
                        }
                    }
                    continue
                }
                let columns = duo ? 3 : (width < 700 ? 3 : 2)
                let w = duo ? 330 : (width < 700 ? 315 : 615)
                let h = w * height / width
                let lines = (pages.count + columns - 1) / columns
                let sheet = try XCTUnwrap(NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: w * columns,
                    pixelsHigh: h * lines, bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true,
                    isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0))
                for (i, pair) in pages.enumerated() {
                    let (name, page) = pair
                    // These samples normally live inside a scroll view. When the content
                    // grows taller than the window, start at its title, never halfway down it.
                    let scrolls = !duo && ["answer", "changes", "models"].contains(name)
                    let sample = scrolls ? AnyView(ScrollView { page }) : scene(name, page)
                    let content = sample.environment(app).environment(window).environment(keymap)
                        .defaultAppStorage(defaults).environment(\.colorScheme, light ? .light : .dark)
                        .dynamicTypeSize(variant == "large" ? .accessibility1 : .large)
                        .environment(\.displayScale, CGFloat(detail))
                        .frame(width: CGFloat(width), height: CGFloat(height)).background(HG.background)
                    let host = NSHostingView(rootView: content)
                    host.appearance = NSAppearance(named: light ? .aqua : .darkAqua)
                    host.frame = NSRect(x: 0, y: 0, width: width, height: height)
                    host.layoutSubtreeIfNeeded()
                    // Fix the scale even on a machine with a Retina display.
                    let rep = try XCTUnwrap(NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: width * detail,
                        pixelsHigh: height * detail, bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true,
                        isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0))
                    rep.size = host.bounds.size
                    host.cacheDisplay(in: host.bounds, to: rep)
                    if detail == 1 { checkEdges(rep, page: name, fold: duo ? fit : nil) }
                    let data = try XCTUnwrap(rep.representation(using: .png, properties: [:]))
                    try data.write(to: output.appendingPathComponent("\(name)-\(label).png"))
                    NSGraphicsContext.saveGraphicsState()
                    NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: sheet)
                    rep.draw(in: NSRect(x: i % columns * w, y: (lines - 1 - i / columns) * h,
                                        width: w - 2, height: h - 2))
                    NSGraphicsContext.restoreGraphicsState()
                }
                let png = try XCTUnwrap(sheet.representation(using: .png, properties: [:]))
                try png.write(to: output.appendingPathComponent("sheet-\(group)-\(label).png"))
            }
        }
    }

    /// Bitmap caching drops shaders. ImageRenderer alone drops native controls.
    static func snapshot(_ host: NSView, width: Int, height: Int) throws -> NSBitmapImageRep {
        host.layoutSubtreeIfNeeded()
        let bitmap = try XCTUnwrap(host.bitmapImageRepForCachingDisplay(in: host.bounds))
        host.cacheDisplay(in: host.bounds, to: bitmap)
        let device = try XCTUnwrap(MTLCreateSystemDefaultDevice())
        let queue = try XCTUnwrap(device.makeCommandQueue())
        let descriptor = MTLTextureDescriptor.texture2DDescriptor(pixelFormat: .bgra8Unorm,
            width: width, height: height, mipmapped: false)
        descriptor.usage = [.renderTarget, .shaderRead, .shaderWrite]
        descriptor.storageMode = .shared
        let texture = try XCTUnwrap(device.makeTexture(descriptor: descriptor))
        let renderer = CARenderer(mtlTexture: texture, options: [kCARendererMetalCommandQueue: queue])
        host.wantsLayer = true
        let root = CALayer()
        root.frame = host.bounds
        root.sublayerTransform = CATransform3DMakeScale(1, -1, 1)
        root.addSublayer(try XCTUnwrap(host.layer))
        renderer.layer = root
        renderer.bounds = root.bounds
        host.layoutSubtreeIfNeeded()
        host.displayIfNeeded()
        CATransaction.flush()
        renderer.beginFrame(atTime: CACurrentMediaTime(), timeStamp: nil)
        renderer.addUpdate(root.bounds)
        renderer.render()
        renderer.endFrame()
        let fence = try XCTUnwrap(queue.makeCommandBuffer())
        fence.commit()
        fence.waitUntilCompleted()
        if let error = fence.error { throw error }
        let context = try XCTUnwrap(CGContext(data: nil, width: width, height: height,
            bitsPerComponent: 8, bytesPerRow: width * 4, space: CGColorSpace(name: CGColorSpace.sRGB)!,
            bitmapInfo: CGBitmapInfo.byteOrder32Little.rawValue | CGImageAlphaInfo.premultipliedFirst.rawValue))
        texture.getBytes(try XCTUnwrap(context.data), bytesPerRow: context.bytesPerRow,
                         from: MTLRegionMake2D(0, 0, width, height), mipmapLevel: 0)
        return NSBitmapImageRep(cgImage: try XCTUnwrap(context.makeImage()))
    }

    /// A missing library, an invisible view and a stopped capture clock must all fail the book.
    private func checkShader(in folder: URL) throws {
        let mixed = Clip(width: 180, height: 90, duration: 1, layered: true) { _ in
            HStack(spacing: 0) {
                BlackHoleView(state: .running, size: 90)
                NativeSwatch().frame(width: 90, height: 90)
            }
        }
        let page = NSBitmapImageRep(cgImage: try mixed.image(at: 0))
        XCTAssertEqual(page.pixelsWide, 360)
        let swatch = try XCTUnwrap(page.colorAt(x: 270, y: 90)?.usingColorSpace(.sRGB))
        XCTAssertGreaterThan(swatch.greenComponent, 0.9)
        XCTAssertLessThan(swatch.redComponent, 0.1)
        let disk = (0..<180).compactMap { page.colorAt(x: $0, y: 90)?.usingColorSpace(.sRGB)?.redComponent }
        XCTAssertGreaterThan(disk.max() ?? 0, 0.5)
        for scale in 1...3 {
            let shot = Clip(width: 280, height: 280, duration: 1, scale: scale) { _ in
                BlackHoleView(state: .running, size: 280)
            }
            func frame(_ seconds: Double) throws -> Data {
                let rep = NSBitmapImageRep(cgImage: try shot.image(at: seconds))
                let row = (0..<rep.pixelsWide).compactMap { rep.colorAt(x: $0, y: rep.pixelsHigh / 2)?.usingColorSpace(.sRGB)?.redComponent }
                XCTAssertGreaterThan(row.max() ?? 0, 0.5)
                XCTAssertLessThan(row.min() ?? 1, 0.1)
                return try XCTUnwrap(rep.representation(using: .png, properties: [:]))
            }
            let start = try frame(0)
            XCTAssertEqual(start, try frame(0))
            XCTAssertNotEqual(start, try frame(0.5))
            try start.write(to: folder.appendingPathComponent("hole-\(scale)x.png"))
        }
    }
}

private struct NativeSwatch: NSViewRepresentable {
    func makeNSView(context: Context) -> NSView {
        let view = NSView()
        view.wantsLayer = true
        view.layer?.backgroundColor = NSColor.green.cgColor
        return view
    }

    func updateNSView(_ view: NSView, context: Context) {}
}

private extension WindowFit {
    /// A display that opens like a book: its fold stands upright in a wide window, and lies level
    /// once the phone is turned.
    static func halfOpen(_ size: CGSize) -> WindowFit {
        WindowFit(size: size, fold: size.width > size.height
            ? CGRect(x: size.width / 2 - 20, y: 0, width: 40, height: size.height)
            : CGRect(x: 0, y: size.height / 2 - 20, width: size.width, height: 40))
    }
}

/// The panels are shared views. The phone host itself needs UIKit.
private struct PhoneSample: View {
    let page: AnyView
    let title: String
    let sessions: [SessionSummary]
    @Environment(\.windowFit) private var fit

    var body: some View {
        switch title {
        case "terminal":
            VStack(spacing: 0) {
                ScrollView { page }.frame(maxHeight: fit.above)
                if fit.across { Spacer(minLength: fit.gap) }
                TerminalKeyBar(model: .constant(TerminalKeyBarModel()), onAction: { _ in })
            }
        case "answer", "changes", "file":
            ReadingColumns {
                ScrollView {
                    VStack(alignment: .leading, spacing: 20) {
                        if title == "answer" {
                            ForEach(sessions) { session in
                                Text(session.title).foregroundStyle(HG.ink)
                            }
                        } else {
                            Text("Shipping/Delivery.swift")
                            Text("DeliveryTests.swift")
                        }
                    }.padding()
                }
            } detail: {
                if title == "file" {
                    page
                } else {
                    conversation
                }
            }
        case "checks", "models", "space", "snippets", "login", "sessions":
            ScrollView { page.frame(maxWidth: ScreenWidth.column) }
        default:
            page
        }
    }

    private var conversation: some View {
        VStack(spacing: 0) {
            ScrollView { page.frame(maxWidth: ScreenWidth.column) }
                .frame(maxHeight: fit.above)
            if fit.across { Spacer(minLength: fit.gap) }
            HStack {
                if title == "answer" {
                    TextField("Message", text: .constant("Check the cutoff for"))
                    Button("Send") {}
                } else {
                    Button("Review") {}
                }
            }
            .frame(maxWidth: ScreenWidth.column, minHeight: 44)
            .padding()
        }
    }
}
