import AppKit
import Observation
import SwiftUI

/// The mark in the menu bar and the panel under it.
@MainActor
final class StatusItem {
    private let desk: Desk
    private var item: NSStatusItem?
    private var panel: NSPanel?
    private var watchers: [Any] = []

    init(desk: Desk) { self.desk = desk }

    /// Follows the setting and whether something waits.
    func follow() {
        let (shows, waitingCount) = withObservationTracking {
            _ = AppLanguage.shared.tag
            return (desk.app.preferences.showsMenuBarItem, desk.app.groups.waiting.count)
        } onChange: { [weak self] in
            Task { @MainActor in self?.follow() }
        }
        desk.followDock()
        #if !HG_TESTING
        guard shows else {
            close()
            if let item { NSStatusBar.system.removeStatusItem(item) }
            item = nil
            return
        }
        let item = item ?? make()
        let waits = waitingCount > 0
        let label = waits ? Copy.List.menuBarNeedYou(waitingCount) : Copy.Screen.labelHypergravity
        let image = MenuBarMark.image(isWaiting: waits)
        image.accessibilityDescription = label
        item.button?.image = image
        item.button?.toolTip = label
        #else
        _ = (shows, waitingCount)
        #endif
    }

    private func make() -> NSStatusItem {
        let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        item.button?.target = self
        item.button?.action = #selector(toggle)
        item.button?.toolTip = Copy.Screen.labelHypergravity
        self.item = item
        return item
    }

    @objc private func toggle() {
        if panel == nil { open() } else { close() }
    }

    /// Shows once where it went when its last window was closed.
    func introduce() {
        guard item != nil, panel == nil, !desk.app.preferences.knowsMenuBar else { return }
        desk.app.preferences.knowsMenuBar = true
        open(isIntroduction: true)
    }

    private func open(isIntroduction: Bool = false) {
        guard let button = item?.button, let bar = button.window else { return }
        let panel = Self.makePanel(desk.app, isIntroduction: isIntroduction)
        let place = bar.convertToScreen(button.convert(button.bounds, to: nil))
        let screen = (bar.screen ?? NSScreen.main)?.visibleFrame ?? .zero
        let x = min(max(place.midX - panel.frame.width / 2, screen.minX + 8), screen.maxX - panel.frame.width - 8)
        panel.setFrameTopLeftPoint(NSPoint(x: x, y: place.minY - 6))
        panel.makeKeyAndOrderFront(nil)
        self.panel = panel
        button.highlight(true)
        // A click anywhere else, or Escape, puts it away.
        let elsewhere = NSEvent.addGlobalMonitorForEvents(matching: [.leftMouseDown, .rightMouseDown]) { [weak self] _ in
            Task { @MainActor in self?.close() }
        }
        let here = NSEvent.addLocalMonitorForEvents(matching: [.keyDown, .leftMouseDown]) { [weak self] event in
            // What opens above the panel, such as the list of models, belongs to it and takes its own Escape.
            let isAbove = event.window.map { $0 !== self?.panel && $0.isAbove(self?.panel) } ?? false
            if event.type == .keyDown, event.keyCode == 53, !isAbove {
                self?.close()
                return nil
            }
            if event.type == .leftMouseDown, !isAbove, let window = event.window, window !== self?.panel, window !== self?.item?.button?.window {
                self?.close()
            }
            return event
        }
        watchers = [elsewhere, here].compactMap { $0 }
    }

    func close() {
        watchers.forEach(NSEvent.removeMonitor)
        watchers = []
        item?.button?.highlight(false)
        panel?.orderOut(nil)
        panel?.contentViewController = nil
        panel = nil
    }

    static func makePanel(_ app: AppModel, isIntroduction: Bool = false) -> NSPanel {
        let host = NSHostingController(rootView: MenuBarPanel(isIntroduction: isIntroduction).environment(app).appLanguage())
        host.sizingOptions = [.preferredContentSize]
        host.safeAreaRegions = []
        let panel = FloatingPanel(contentViewController: host)
        panel.level = .popUpMenu
        panel.setContentSize(host.view.fittingSize)
        return panel
    }
}

extension NSWindow {
    /// It hangs on that window, as a popover does, or on one that does.
    func isAbove(_ other: NSWindow?) -> Bool {
        guard let other else { return false }
        return sequence(first: self, next: \.parent).dropFirst().contains { $0 === other }
    }
}

/// A panel without a title bar that can take keys while another app stays in front.
final class FloatingPanel: NSPanel {
    convenience init(contentViewController: NSViewController) {
        self.init(contentRect: .zero, styleMask: [.borderless, .nonactivatingPanel, .fullSizeContentView], backing: .buffered, defer: true)
        self.contentViewController = contentViewController
        isFloatingPanel = true
        isReleasedWhenClosed = false
        hidesOnDeactivate = false
        collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .transient]
        appearance = NSAppearance(named: .darkAqua)
        backgroundColor = .clear
        isOpaque = false
        hasShadow = true
        if let view = contentViewController.view as NSView? {
            view.wantsLayer = true
            view.layer?.cornerRadius = 14
            view.layer?.cornerCurve = .continuous
            view.layer?.masksToBounds = true
            view.layer?.borderWidth = 1
            view.layer?.borderColor = NSColor(HG.rule).cgColor
        }
    }

    override var canBecomeKey: Bool { true }
}
