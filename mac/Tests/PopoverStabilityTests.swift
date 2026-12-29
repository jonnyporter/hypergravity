import AppKit
import SwiftUI
import XCTest

@MainActor final class PopoverStabilityTests: XCTestCase {
    func testInlineChooserSizesNormallyAgainWhenClosed() async throws {
        func button(_ name: String, open: Bool) -> some View {
            Button(name) {}.buttonStyle(.macQuiet()).lineLimit(1).modifier(PickerAnchor(isOpen: open))
        }
        let host = NSHostingView(rootView: button("Short", open: false))
        let window = NSWindow(contentRect: .init(origin: .zero, size: host.fittingSize),
                              styleMask: .borderless, backing: .buffered, defer: true)
        window.contentView = host
        defer { window.contentView = nil }
        host.layoutSubtreeIfNeeded()
        let before = host.fittingSize
        try await Task.sleep(for: .milliseconds(60))
        host.rootView = button("A much longer model name", open: true)
        XCTAssertEqual(host.fittingSize, before)
        host.rootView = button("A much longer model name", open: false)
        XCTAssertGreaterThan(host.fittingSize.width, before.width)
    }

    @Observable final class Selection {
        var level = ReasoningEffort.ultra
        var fast = false
        var request = 0
        @ObservationIgnored var close: (() -> Void)?
        @ObservationIgnored weak var page: NSView?
        @ObservationIgnored weak var button: NSView?
        @ObservationIgnored weak var folder: NSView?
    }

    private struct Probe: NSViewRepresentable {
        let found: (NSView) -> Void
        func makeNSView(context: Context) -> NSView {
            let view = NSView()
            found(view)
            return view
        }
        func updateNSView(_ view: NSView, context: Context) {}
    }

    private struct EndOfRow: View {
        let choice: BoxChoice
        @Bindable var model: Selection

        var body: some View {
            let words = ChosenWords(model: "GPT-6.3-Astra", rest: model.fast ? "Persistent, Fast" : "Low")
            let mode = model.fast ? "Confirm" : "Auto"
            let folder = model.fast ? "Harbor copy" : "Harbor"
            HStack {
                Spacer(minLength: 0)
                ChoiceButton(choice: choice, title: choice == .mode ? mode : folder,
                             words: choice == .worker ? words : nil, label: choice.rawValue, request: model.request) { close in
                    Text("Options").frame(height: 100)
                        .background(Probe { model.page = $0 })
                        .onAppear { model.close = close }
                }
                .background(Probe { model.button = $0 })
            }
            .frame(width: 340, height: 48)
            .macLook()
        }
    }

    func testTrailingAnchorAndOtherChoices() async throws {
        guard ProcessInfo.processInfo.environment["HG_PICKER_SAMPLE"] != nil else { return }
        try PictureBookTests.registerFonts()
        for choice in [BoxChoice.worker, .mode, .folder] {
            let state = Selection()
            let host = NSHostingView(rootView: EndOfRow(choice: choice, model: state))
            let window = NSWindow(contentRect: .init(origin: .zero, size: host.fittingSize),
                                  styleMask: .borderless, backing: .buffered, defer: false)
            window.isReleasedWhenClosed = false
            window.contentView = host
            window.alphaValue = 0
            window.center()
            window.orderBack(nil)
            defer {
                state.close = nil
                window.orderOut(nil)
                window.close()
            }
            try await Task.sleep(for: .milliseconds(180))
            state.request += 1
            try await Task.sleep(for: .milliseconds(360))
            let popup = try XCTUnwrap(state.page?.window)
            let before = popup.frame
            let width = try XCTUnwrap(state.button?.bounds.width)
            state.fast = true
            try await Task.sleep(for: .milliseconds(200))
            XCTAssertTrue(popup.isVisible)
            XCTAssertEqual(popup.frame, before)
            XCTAssertEqual(state.button?.bounds.width, width)
            state.close?()
            try await Task.sleep(for: .milliseconds(240))
            XCTAssertGreaterThan(try XCTUnwrap(state.button?.bounds.width), width)
        }
    }

    private struct Sample: View {
        @Bindable var model: Selection
        let width: CGFloat
        let levels: [ReasoningEffort] = [.low, .medium, .high, .xhigh, .max, .ultra, .persistent]
        var body: some View {
            let words = ChosenWords(model: "GPT-6.3-Astra", levels: levels, effort: model.level, isFast: model.fast)
            let worker = Worker(agentID: "codex", modelID: "gpt-6.3-astra")
            let choices = ModelChoices(ChooserSample.everybody, chosen: [worker])
            var dials = ModelDials()
            dials.levels = levels
            dials.effort = $model.level
            dials.isFast = $model.fast
            dials.fastPrice = "2x speed, increased usage"
            return MessageBox(prompt: "What do you want to work on?", text: .constant(""), pictures: .constant([]), onSend: {}) {
                ChoiceButton(choice: .mode, title: "Auto", label: "Mode") { _ in EmptyView() }
                ChoiceButton(choice: .worker, title: "", words: words, label: "Model", isBare: true, request: model.request) { close in
                    ModelChooser(choices, dials: dials, desk: ChooserDesk(browse: { _ in }),
                                 onTake: { _ in }, onClose: close)
                        .background(Probe { model.page = $0 })
                        .onAppear { model.close = close }
                }
                .background(Probe { model.button = $0 })
                ChoiceButton(choice: .folder, title: "No folder", label: "Folder") { _ in EmptyView() }
                    .background(Probe { model.folder = $0 })
            } actions: { SendButton(isFilled: false) {} }
            .frame(width: width)
            .macLook()
        }
    }

    /// Opt in with HG_PICKER_SAMPLE set to an output folder. Native popovers
    /// need a window server. The ordinary suite never orders a window.
    func testLivePicker() async throws {
        guard let path = ProcessInfo.processInfo.environment["HG_PICKER_SAMPLE"] else { return }
        try PictureBookTests.registerFonts()
        let screen = try XCTUnwrap(NSScreen.main?.visibleFrame)
        for width in [680.0, 455.0, 400.0, 330.0] {
            let state = Selection()
            let host = NSHostingView(rootView: Sample(model: state, width: width).environment(WindowModel()))
            let rect = NSRect(x: screen.midX - width / 2 + 120, y: screen.maxY - 220, width: width, height: 172)
            let window = NSWindow(contentRect: rect, styleMask: .borderless, backing: .buffered, defer: false)
            window.isReleasedWhenClosed = false
            window.appearance = NSAppearance(named: .darkAqua)
            window.contentView = host
            window.alphaValue = 0
            window.orderBack(nil)
            defer {
                state.close = nil
                window.orderOut(nil)
                window.close()
            }
            try await Task.sleep(for: .milliseconds(180))
            state.request += 1
            try await Task.sleep(for: .milliseconds(360))
            func frames() throws -> [NSRect] {
                let popover = try XCTUnwrap(state.page?.window)
                XCTAssertTrue(popover.isVisible)
                XCTAssertNotEqual(popover, window)
                return try [popover.frame] + [state.button, state.folder].map {
                    let view = try XCTUnwrap($0)
                    return window.convertToScreen(view.convert(view.bounds, to: nil))
                }
            }
            let initial = try frames()
            func capture(_ name: String) throws {
                for (view, kind) in [(host, "box"), (try XCTUnwrap(state.page?.window?.contentView), "popover")] {
                    let image = try XCTUnwrap(view.bitmapImageRepForCachingDisplay(in: view.bounds))
                    view.cacheDisplay(in: view.bounds, to: image)
                    let url = URL(fileURLWithPath: path).appendingPathComponent("\(Int(width))-\(name)-\(kind).png")
                    try XCTUnwrap(image.representation(using: .png, properties: [:])).write(to: url)
                }
            }
            try capture("ultra")
            for level: ReasoningEffort in [.low, .medium, .high, .xhigh, .max, .ultra, .persistent] {
                state.level = level
                try await Task.sleep(for: .milliseconds(150))
                XCTAssertEqual(try frames(), initial, "\(width) pt at \(level.rawValue)")
                if level == .medium { try capture("medium") }
            }
            state.fast = true
            try await Task.sleep(for: .milliseconds(160))
            XCTAssertEqual(try frames(), initial, "\(width) pt with Fast")
            try capture("fast")
            state.close?()
            try await Task.sleep(for: .milliseconds(240))
            XCTAssertFalse(state.page?.window?.isVisible == true)
            let updated = try XCTUnwrap(state.button?.frame.width)
            XCTAssertGreaterThan(updated, initial[1].width)
            state.request += 1
            try await Task.sleep(for: .milliseconds(360))
            let reopened = try frames()
            XCTAssertEqual(reopened[1].width, updated)
            state.fast = false
            state.level = .low
            try await Task.sleep(for: .milliseconds(160))
            XCTAssertEqual(try frames(), reopened)
            state.close?()
            try await Task.sleep(for: .milliseconds(240))
        }
    }
}
