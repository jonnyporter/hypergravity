import AppKit
import SwiftUI

extension EnvironmentValues {
    /// The black holes stand still while another app is in front, so the graphics chip is
    /// free for the model.
    @Entry var holesRest = false
}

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

/// Tells what is inside whether anyone can see it. A covered or minimized window costs
/// nothing, and the helper is asked less often while no window is on screen.
private struct WindowLife: ViewModifier {
    @Environment(AppModel.self) private var app

    @State private var window: NSWindow?
    @State private var isVisible = false
    @State private var isInFront = NSApplication.shared.isActive
    /// A panel is in use whenever it is open, even while another app is in front.
    let isPanel: Bool
    let onWindow: (NSWindow) -> Void

    func body(content: Content) -> some View {
        content
            .environment(\.scenePhase, isVisible ? .active : .background)
            .environment(\.holesRest, !isPanel && !isInFront)
            .background(WindowReader { found in
                window = found
                if let found {
                    found.backgroundColor = NSColor(HG.background)
                    found.appearance = NSAppearance(named: .darkAqua)
                    onWindow(found)
                }
                look()
            })
            .onReceive(NotificationCenter.default.publisher(for: NSWindow.didChangeOcclusionStateNotification)) { note in
                if note.object as? NSWindow === window { look() }
            }
            .onReceive(NotificationCenter.default.publisher(for: NSWindow.willCloseNotification)) { note in
                if note.object as? NSWindow === window { set(false) }
            }
            .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in isInFront = true }
            .onReceive(NotificationCenter.default.publisher(for: NSApplication.didResignActiveNotification)) { _ in isInFront = false }
            .onDisappear { set(false) }
    }

    private func look() { set(window?.occlusionState.contains(.visible) == true) }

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
