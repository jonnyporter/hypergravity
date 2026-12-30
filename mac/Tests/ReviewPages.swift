import SwiftUI
import XCTest

extension PictureBookTests {
    func testReviewPages() async throws {
        guard ProcessInfo.processInfo.environment["HG_NEW_PICTURES"] != nil else { return }
        try Self.registerFonts()
        let request = RequestPageWork(title: "Review") { throw APIError.serverError(statusCode: 404, message: "") }
        for scene in ["loading", "missing"] {
            if scene == "missing" { await request.load() }
            for phone in [false, true] {
                try drawPage("request-" + scene, phone: phone) { RequestPageView(page: request) { _ in } }
            }
        }
    }

    func testAsking() throws {
        guard ProcessInfo.processInfo.environment["HG_NEW_PICTURES"] != nil else { return }
        try Self.registerFonts()
        let args = #"{"agent":"Codex","task":"Check that the calendar remembers the date when you return from another project.\nTry a different month too.","session":"other"}"#
        let call = ToolCallItem(id: "ask", name: "helper", argumentsJSON: args, status: .running)
        var finished = call
        finished.status = .completed
        finished.output = "Codex has finished.\n\nThe calendar opens on the date you picked, including after you switch to another project and back."
        var stopped = call
        stopped.status = .error
        stopped.output = "Codex ended early. The project folder could not be opened."
        for phone in [true, false] {
            for scene in ["asking", "answer", "away"] {
                try drawPage(scene, phone: phone) {
                    ScrollView {
                        VStack(alignment: .leading, spacing: 18) {
                            if scene == "asking" {
                                StepRow(step: .init(id: "running", tools: [call]), isOpen: false, onToggle: {})
                                StepRow(step: .init(id: "watch", tools: [call]), isOpen: true, onToggle: {})
                            } else {
                                StepRow(step: .init(id: "done", tools: [scene == "away" ? stopped : finished]),
                                        isOpen: true, onToggle: {})
                            }
                        }
                        .environment(\.openAskedSession, { _ in })
                        .environment(\.isMacInReach, scene != "away")
                        .padding(20).frame(maxWidth: 640)
                    }
                }
            }
        }
    }

    func testPicturesFitAConversation() throws {
        try Self.registerFonts()
        let picture = try pictureURL()
        for count in [1, 2, 3, 4, 5, 20] {
            let row = MessagePictures(pictures: Array(repeating: picture, count: count))
            let measured = NSHostingController(rootView: row).sizeThatFits(in: CGSize(width: 260, height: 1800))
            XCTAssertLessThanOrEqual(measured.width, 260, "\(count) pictures")
            XCTAssertGreaterThanOrEqual(measured.height, 44)
        }
    }

    func testPictures() async throws {
        guard let path = ProcessInfo.processInfo.environment["HG_NEW_PICTURES"] else { return }
        try Self.registerFonts()
        let picture = try pictureURL()
        let preview = try XCTUnwrap(PicturePreview([.dataURL(picture)], index: 0, in: URL(fileURLWithPath: path)))
        let original = try XCTUnwrap(NSImage(contentsOf: preview.selected))
        for phone in [true, false] {
            try drawPage("original", phone: phone) {
                Image(nsImage: original).resizable().scaledToFit().padding()
            }
            try await drawPictures(phone: phone) {
                VStack(alignment: .trailing, spacing: 18) {
                    OwnMessage(text: "", pictures: [picture, picture, picture])
                    OwnMessage(text: "", pictures: [picture, picture, picture, picture])
                    MessagePictures(pictures: ["data:image/png;base64,bm8="], maxWidth: 130)
                }
                .padding(.horizontal, 20)
            }
        }
    }

    private func pictureURL() throws -> String {
        let content = VStack(alignment: .leading) {
            Text("December").type(.label)
            Text("28").type(.headline)
        }
        .padding(.horizontal, 50).padding(.vertical, 12)
        .background(HG.accentSoft).foregroundStyle(HG.ink).environment(\.colorScheme, .dark)
        let bitmap = NSBitmapImageRep(cgImage: try XCTUnwrap(ImageRenderer(content: content).cgImage))
        let bytes = try XCTUnwrap(bitmap.representation(using: .png, properties: [:]))
        return "data:image/png;base64," + bytes.base64EncodedString()
    }

    func testScreenSizes() throws {
        guard ProcessInfo.processInfo.environment["HG_NEW_PICTURES"] != nil else { return }
        try Self.registerFonts()
        for scene in ["check", "locked", "unknown", "missing", "view", "control", "typing"] {
            let waiting = scene == "check" || scene == "locked"
            let facts = MacFacts(locked: scene == "unknown" ? nil : scene == "locked", battery: false,
                                 lidClosed: false, question: false, recording: scene != "missing",
                                 accessibility: true, lowDisk: false, busy: waiting,
                                 waiting: waiting ? [.init(session: "1", agent: "Codex", why: "Which date should I keep?")] : [],
                                 mode: "control", prepared: true)
            try drawPage("screen-" + scene, phone: true) {
                VStack(spacing: 8) {
                    if ["view", "control", "typing"].contains(scene) {
                        HG.background
                        ScreenControls(ready: true, control: scene != "view", notice: nil, keyboard: .constant(scene == "typing"),
                                       tapKeys: .constant(["cmd"]), stop: {}) {
                            ScrollView(.horizontal) { ScreenKeys(modifiers: .constant([]), key: { _ in }) }
                        }
                        if scene == "typing" { HG.raised.frame(height: 210) }
                    } else {
                        ScrollView { MacCheckDetails(facts: facts, problem: nil, notice: nil, open: { _ in }) }
                        MacCheckActions(facts: facts, retry: false, preparing: false,
                                        open: { _ in }, start: { _ in }, prepare: {}, refresh: {})
                            .padding(.horizontal, Space.side)
                    }
                }.padding(.vertical, 12).background(HG.background)
            }
        }
        try drawPage("screen-options", phone: false) {
            ScreenOptions(access: ScreenAccess(decision: nil, prepared: true, mode: "control"),
                          granted: ["accessibility"], persistent: true, busy: false, failed: false, unavailable: false,
                          change: { _ in }, ask: { _ in }).frame(width: 500)
        }
    }
}

@MainActor
private func drawPictures<V: View>(phone: Bool, @ViewBuilder page: () -> V) async throws {
    guard let path = ProcessInfo.processInfo.environment["HG_NEW_PICTURES"] else { return }
    let large = ProcessInfo.processInfo.environment["HG_BOOK_VARIANT"] == "large"
    let sizes = phone ? [(320, 568), (390, 844)] : [(820, 640), (1440, 900)]
    for (width, height) in sizes {
        let content = page()
            .environment(\.colorScheme, .dark).environment(\.displayScale, 1)
            .dynamicTypeSize(large ? .accessibility5 : .large)
            .frame(width: CGFloat(width), height: CGFloat(height))
            .background(HG.raised)
        let controller = NSHostingController(rootView: content)
        let host = controller.view
        host.appearance = NSAppearance(named: .darkAqua)
        host.frame = NSRect(x: 0, y: 0, width: width, height: height)
        host.layoutSubtreeIfNeeded()
        let surface = NSWindow(contentRect: host.bounds, styleMask: .borderless, backing: .buffered, defer: true)
        surface.contentViewController = controller
        defer { surface.contentViewController = nil }
        controller.viewWillAppear()
        host.layoutSubtreeIfNeeded()
        controller.viewDidAppear()
        try await Task.sleep(for: .milliseconds(300))
        host.layoutSubtreeIfNeeded()
        XCTAssertFalse(surface.isVisible)
        let image = try XCTUnwrap(NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: width, pixelsHigh: height,
            bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB,
            bytesPerRow: 0, bitsPerPixel: 0))
        host.cacheDisplay(in: host.bounds, to: image)
        let data = try XCTUnwrap(image.representation(using: .png, properties: [:]))
        try data.write(to: URL(fileURLWithPath: path).appending(path: "pictures-\(width).png"))
    }
}
