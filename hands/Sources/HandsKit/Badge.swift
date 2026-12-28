import AppKit
import Carbon.HIToolbox

/// What the person sees while an agent works: a small mark on the window it works in, and a place in the menu bar. Both
/// can stop it, and so can Escape three times or Control and Escape.
@MainActor
final class Badge {
    private let watch: Watch
    private var panels: [String: NSPanel] = [:]
    private var item: NSStatusItem?
    private var key: EventHotKeyRef?
    private var timer: Timer?
    private var escapeMonitor: Any?
    private var words = Question.Words(badge: "", stop: "")
    private var sessions: Set<String> = []

    init(watch: Watch) { self.watch = watch }

    func show(_ session: String, _ words: Question.Words) {
        self.words = words
        sessions.insert(session)
        if item == nil {
            let made = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
            made.button?.image = NSImage(systemSymbolName: "stop.circle", accessibilityDescription: words.stop)
            made.button?.toolTip = words.stop
            made.button?.target = self
            made.button?.action = #selector(stopFromMenu)
            made.button?.setAccessibilityLabel(words.stop)
            item = made
            listen()
        }
        update()
    }

    func hide(_ session: String?) {
        if let session { sessions.remove(session) } else { sessions = [] }
        update()
        guard sessions.isEmpty else { return }
        if let item { NSStatusBar.system.removeStatusItem(item) }
        item = nil
        if let key { UnregisterEventHotKey(key) }
        key = nil
    }

    /// Between tasks only Escape matters. No window needs following.
    func update() {
        follow()
        if watch.isIdle || sessions.isEmpty {
            timer?.invalidate()
            timer = nil
            if !sessions.isEmpty, escapeMonitor == nil {
                escapeMonitor = NSEvent.addGlobalMonitorForEvents(matching: .keyDown) { [watch] event in
                    if event.keyCode == kVK_Escape, !event.isARepeat { watch.escapeWhileIdle(at: event.timestamp) }
                }
            }
        } else if timer == nil {
            let timer = Timer(timeInterval: 0.4, repeats: true) { [weak self] _ in MainActor.assumeIsolated { self?.follow() } }
            RunLoop.main.add(timer, forMode: .common)
            self.timer = timer
        }
        if let escapeMonitor, timer != nil || sessions.isEmpty {
            NSEvent.removeMonitor(escapeMonitor)
            self.escapeMonitor = nil
        }
    }

    var isListening: Bool { key != nil }

    @objc private func stopFromMenu() { watch.stop(nil, by: "menu") }

    /// Control and Escape. This way of listening needs no permission and works also while somebody types a password.
    private func listen() {
        guard key == nil else { return }
        if !Self.isInstalled {
            var kind = EventTypeSpec(eventClass: OSType(kEventClassKeyboard), eventKind: UInt32(kEventHotKeyPressed))
            InstallEventHandler(GetEventDispatcherTarget(), { _, _, _ in
                MainActor.assumeIsolated { Badge.pressed?() }
                return noErr
            }, 1, &kind, nil, nil)
            Self.isInstalled = true
        }
        Self.pressed = { [weak self] in self?.watch.stop(nil, by: "key") }
        RegisterEventHotKey(UInt32(kVK_Escape), UInt32(controlKey), EventHotKeyID(signature: 0x4879_7065, id: 1), GetEventDispatcherTarget(), 0, &key)
    }

    private static var isInstalled = false
    private static var pressed: (() -> Void)?

    // MARK: The mark on the window

    /// Puts the mark on each window that is worked in, right over it and under everything that covers it.
    private func follow() {
        let places = watch.places.filter { sessions.contains($0.session) }
        for (session, panel) in panels where !places.contains(where: { $0.session == session }) {
            panel.orderOut(nil)
            panels[session] = nil
        }
        guard !places.isEmpty else { return }
        let windows = watch.senses.windows
        for place in places {
            guard let window = windows.first(where: { place.ids.contains($0.id) }), window.frame.width > 160 else {
                panels[place.session]?.orderOut(nil)
                continue
            }
            let panel = panels[place.session] ?? makePanel(words)
            panels[place.session] = panel
            let size = panel.frame.size, height = NSScreen.screens.first?.frame.height ?? 0
            // Beside the title, on the right. The window server counts from the top.
            panel.setFrameOrigin(NSPoint(x: window.frame.maxX - size.width - 8, y: height - window.frame.minY - size.height - 5))
            panel.level = NSWindow.Level(rawValue: window.level)
            if !isRightOver(panel, window, windows) { panel.order(.above, relativeTo: Int(window.id)) }
        }
    }

    private func isRightOver(_ panel: NSPanel, _ window: ScreenWindow, _ windows: [ScreenWindow]) -> Bool {
        guard let ours = windows.firstIndex(where: { $0.id == CGWindowID(panel.windowNumber) }), let theirs = windows.firstIndex(of: window) else { return false }
        return ours == theirs - 1
    }

    func makePanel(_ words: Question.Words) -> NSPanel {
        let label = NSTextField(labelWithString: words.badge)
        label.font = .systemFont(ofSize: 11)
        label.textColor = .labelColor
        let stop = NSButton(title: words.stop, target: self, action: #selector(stopFromBadge))
        stop.isBordered = false
        stop.attributedTitle = NSAttributedString(string: words.stop, attributes: [.font: NSFont.systemFont(ofSize: 11, weight: .medium), .foregroundColor: NSColor.labelColor])
        let row = NSStackView(views: [label, stop])
        row.spacing = 8
        row.edgeInsets = NSEdgeInsets(top: 2, left: 8, bottom: 2, right: 8)
        let back = NSVisualEffectView()
        back.material = .popover
        back.state = .active
        back.wantsLayer = true
        back.layer?.cornerRadius = 9
        back.layer?.borderWidth = 0.5
        back.layer?.borderColor = NSColor.separatorColor.cgColor
        back.addSubview(row)
        let size = row.fittingSize
        row.frame = NSRect(origin: .zero, size: size)
        back.frame = row.frame

        // A click on it takes the focus from nobody.
        let panel = NSPanel(contentRect: back.frame, styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        panel.contentView = back
        panel.isOpaque = false
        panel.backgroundColor = .clear
        panel.hasShadow = false
        panel.isReleasedWhenClosed = false
        panel.hidesOnDeactivate = false
        panel.becomesKeyOnlyIfNeeded = true
        panel.animationBehavior = .none
        panel.collectionBehavior = [.fullScreenAuxiliary, .ignoresCycle]
        // Pictures of windows are for the models, and this is not for them.
        panel.sharingType = .none
        return panel
    }

    @objc private func stopFromBadge() { watch.stop(nil, by: "badge") }
}
