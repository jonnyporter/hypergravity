import AppKit
import Combine
import SwiftUI

/// Gives a view the window it stands in.
struct WindowReader: NSViewRepresentable {
    let onChange: (NSWindow?) -> Void

    func makeNSView(context: Context) -> NSView { ReaderView(onChange: onChange) }
    func updateNSView(_ view: NSView, context: Context) {}

    private final class ReaderView: NSView {
        let onChange: (NSWindow?) -> Void

        init(onChange: @escaping (NSWindow?) -> Void) {
            self.onChange = onChange
            super.init(frame: .zero)
        }

        @available(*, unavailable)
        required init?(coder: NSCoder) { fatalError() }

        override func viewDidMoveToWindow() {
            super.viewDidMoveToWindow()
            let window = window
            DispatchQueue.main.async { [onChange] in onChange(window) }
        }
    }
}

/// Tells what is inside whether anyone can see it, and whether it is the window in use. A
/// covered or minimized window costs nothing, one in the background little, and the helper is
/// asked less often while no window is on screen.
private struct WindowLife: ViewModifier {
    @Environment(AppModel.self) private var app

    @State private var window: NSWindow?
    @State private var page = ConfirmationPage()
    @State private var isVisible = false
    @State private var isDisplayAwake = true
    @State private var isInFront = NSApplication.shared.isActive
    /// A panel is in use whenever it is open, even while another app is in front.
    let isPanel: Bool
    let onWindow: (NSWindow) -> Void

    func body(content: Content) -> some View {
        content
            .environment(\.confirmationPage, page)
            .environment(\.scenePhase, isVisible ? .active : .background)
            .environment(\.isInFront, isPanel || isInFront)
            .background(WindowReader { found in
                window = found
                if let found {
                    page.register(found)
                    // Behind the round corners of a floating window there is nothing.
                    if found.isOpaque { found.backgroundColor = NSColor(HG.background) }
                    found.appearance = NSAppearance(named: .darkAqua)
                    onWindow(found)
                }
                look()
                lookInFront()
            })
            .onReceive(NotificationCenter.default.publisher(for: NSWindow.didChangeOcclusionStateNotification)) { note in
                if note.object as? NSWindow === window { look() }
            }
            .onReceive(NotificationCenter.default.publisher(for: NSWindow.willCloseNotification)) { note in
                if note.object as? NSWindow === window { set(false) }
            }
            .onReceive(Self.sight) { note in
                switch note.name {
                case NSWorkspace.screensDidSleepNotification:
                    isDisplayAwake = false
                    set(false)
                case NSWorkspace.screensDidWakeNotification:
                    isDisplayAwake = true
                    set(canBeSeen)
                default: look()
                }
            }
            .onReceive(Self.front) { _ in lookInFront() }
            .onDisappear { set(false) }
    }

    /// Everything after which a window may be seen or not, besides what the window says itself.
    private static let sight = Publishers.MergeMany([
        (NotificationCenter.default, NSApplication.didHideNotification),
        (NotificationCenter.default, NSApplication.didUnhideNotification),
        (NSWorkspace.shared.notificationCenter, NSWorkspace.screensDidSleepNotification),
        (NSWorkspace.shared.notificationCenter, NSWorkspace.screensDidWakeNotification),
    ].map { $0.0.publisher(for: $0.1) })

    /// Everything after which another window may be the one in use.
    private static let front = Publishers.MergeMany([
        NSApplication.didBecomeActiveNotification, NSApplication.didResignActiveNotification,
        NSWindow.didBecomeKeyNotification, NSWindow.didResignKeyNotification,
        NSWindow.didBecomeMainNotification, NSWindow.didResignMainNotification,
    ].map { NotificationCenter.default.publisher(for: $0) })

    /// Not covered, not minimized, and on the space that is shown.
    private var canBeSeen: Bool {
        !NSApplication.shared.isHidden && window?.occlusionState.contains(.visible) == true
    }

    private func look() { set(isDisplayAwake && canBeSeen) }

    private func lookInFront() {
        var isNow = NSApplication.shared.isActive && window.map { $0.isKeyWindow || $0.isMainWindow } == true
        #if HG_TESTING
        if let pretended = Driver.pretendsInFront { isNow = pretended }
        #endif
        if isNow != isInFront { isInFront = isNow }
    }

    private func set(_ visible: Bool) {
        guard visible != isVisible else { return }
        isVisible = visible
        app.visibleWindows += visible ? 1 : -1
    }
}

extension View {
    /// For the outermost view of every window.
    func windowLife(isPanel: Bool = false, onWindow: @escaping (NSWindow) -> Void = { _ in }) -> some View {
        modifier(WindowLife(isPanel: isPanel, onWindow: onWindow))
    }

    /// Dark, in the app's own colors.
    func macLook() -> some View {
        preferredColorScheme(.dark)
            .tint(HG.accent)
            .foregroundStyle(HG.ink)
            .background(HG.background)
    }
}
