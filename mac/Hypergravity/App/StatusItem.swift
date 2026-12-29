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
    private var isClosing = false
    private var closeToken = 0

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
            close(animated: false)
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
        let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        item.button?.target = self
        item.button?.action = #selector(toggle)
        item.button?.sendAction(on: [.leftMouseDown])
        item.button?.toolTip = Copy.Screen.labelHypergravity
        self.item = item
        return item
    }

    @objc private func toggle() {
        if panel != nil, !isClosing {
            close(animated: true)
        } else {
            if isClosing { finishCloseImmediately() }
            open()
        }
    }

    /// Shows once where it went when its last window was closed.
    func introduce() {
        guard item != nil, panel == nil, !desk.app.preferences.knowsMenuBar else { return }
        desk.app.preferences.knowsMenuBar = true
        open(isIntroduction: true)
    }

    private func isClickOnStatusButton() -> Bool {
        guard let buttonWindow = item?.button?.window else { return false }
        return buttonWindow.frame.contains(NSEvent.mouseLocation)
    }

    private func open(isIntroduction: Bool = false) {
        guard let button = item?.button, let bar = button.window else { return }
        closeToken += 1
        isClosing = false
        let panel = Self.makePanel(desk.app, isIntroduction: isIntroduction)
        let place = bar.convertToScreen(button.convert(button.bounds, to: nil))
        let screen = (bar.screen ?? NSScreen.main)?.visibleFrame ?? .zero
        let x = min(max(place.midX - panel.frame.width / 2, screen.minX + 8), screen.maxX - panel.frame.width - 8)
        let topY = place.minY - 6
        panel.setFrameTopLeftPoint(NSPoint(x: x, y: topY))
        let targetFrame = panel.frame
        let reduceMotion = NSWorkspace.shared.accessibilityDisplayShouldReduceMotion
        if !reduceMotion {
            var startFrame = targetFrame
            startFrame.origin.y += 6
            panel.setFrame(startFrame, display: false)
            panel.alphaValue = 0
        }
        panel.makeKeyAndOrderFront(nil)
        self.panel = panel
        DispatchQueue.main.async { [weak self] in
            if self?.panel === panel {
                self?.item?.button?.highlight(true)
            }
        }
        if !reduceMotion {
            NSAnimationContext.runAnimationGroup { context in
                context.duration = 0.16
                context.timingFunction = CAMediaTimingFunction(name: .easeOut)
                panel.animator().alphaValue = 1
                panel.animator().setFrame(targetFrame, display: true)
            }
        }
        // A click anywhere outside the panel and the status bar button, or Escape, closes gracefully.
        let elsewhere = NSEvent.addGlobalMonitorForEvents(matching: [.leftMouseDown, .rightMouseDown, .otherMouseDown]) { [weak self] _ in
            Task { @MainActor in
                guard let self, !self.isClickOnStatusButton() else { return }
                self.close(animated: true)
            }
        }
        let here = NSEvent.addLocalMonitorForEvents(matching: [.keyDown, .leftMouseDown, .rightMouseDown, .otherMouseDown]) { [weak self] event in
            guard let self else { return event }
            // What opens above the panel, such as the list of models, belongs to it and takes its own Escape.
            let isAbove = event.window.map { $0 !== self.panel && $0.isAbove(self.panel) } ?? false
            if event.type == .keyDown, event.keyCode == 53, !isAbove {
                self.close(animated: true)
                return nil
            }
            if (event.type == .leftMouseDown || event.type == .rightMouseDown || event.type == .otherMouseDown), !isAbove,
               let window = event.window,
               window !== self.panel,
               window !== self.item?.button?.window,
               !self.isClickOnStatusButton() {
                self.close(animated: true)
            }
            return event
        }
        watchers = [elsewhere, here].compactMap { $0 }
    }

    func close(animated: Bool = false) {
        watchers.forEach(NSEvent.removeMonitor)
        watchers = []
        item?.button?.highlight(false)
        guard let closingPanel = panel else {
            isClosing = false
            return
        }
        let reduceMotion = NSWorkspace.shared.accessibilityDisplayShouldReduceMotion
        guard animated, !reduceMotion else {
            finishCloseImmediately()
            return
        }
        guard !isClosing else { return }
        isClosing = true
        closeToken += 1
        let token = closeToken
        var endFrame = closingPanel.frame
        endFrame.origin.y += 6
        NSAnimationContext.runAnimationGroup { context in
            context.duration = 0.15
            context.timingFunction = CAMediaTimingFunction(name: .easeInEaseOut)
            closingPanel.animator().alphaValue = 0
            closingPanel.animator().setFrame(endFrame, display: true)
        } completionHandler: { [weak self] in
            Task { @MainActor in
                guard let self, self.closeToken == token, self.panel === closingPanel else { return }
                self.finishCloseImmediately()
            }
        }
    }

    private func finishCloseImmediately() {
        closeToken += 1
        isClosing = false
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
