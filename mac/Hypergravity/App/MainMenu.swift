import AppKit

/// The menu bar menu, made from the list of commands.
@MainActor
final class MainMenu: NSObject, NSMenuItemValidation, NSMenuDelegate {
    private let desk: Desk
    private let keymap: KeymapStore
    private let firstResponder: () -> NSResponder?
    private var goMenu = NSMenu()
    private var fixedGoItems = 0
    private var commandItems: [AppCommand: NSMenuItem] = [:]
    private var keyMonitor: Any?

    static let undoSelector = Selector(("undo:"))

    private struct EventBox: @unchecked Sendable {
        let event: NSEvent
    }

    init(
        desk: Desk,
        keymap: KeymapStore? = nil,
        firstResponder: (() -> NSResponder?)? = nil
    ) {
        self.desk = desk
        self.keymap = keymap ?? .shared
        self.firstResponder = firstResponder ?? { NSApplication.shared.keyWindow?.firstResponder }
        super.init()
        NotificationCenter.default.addObserver(
            self,
            selector: #selector(keymapDidChange),
            name: KeymapStore.didChangeNotification,
            object: self.keymap
        )
    }

    deinit {
        NotificationCenter.default.removeObserver(self)
    }

    func install(in application: NSApplication) {
        let built = buildMenu()
        application.mainMenu = built.bar
        application.servicesMenu = built.services
        application.windowsMenu = built.windows
        application.helpMenu = built.help
        installKeyMonitor()
    }

    func installKeyMonitor() {
        stopKeyMonitor()
        keyMonitor = NSEvent.addLocalMonitorForEvents(matching: .keyDown) { [weak self] event in
            let box = EventBox(event: event)
            let consumed = MainActor.assumeIsolated { () -> Bool in
                guard let self,
                      let eventWindow = box.event.window,
                      let shown = self.desk.windows.first(where: { $0.window === eventWindow }),
                      let model = shown.model else {
                    return false
                }
                return self.handleKeyEvent(box.event, in: model, responder: eventWindow.firstResponder) == nil
            }
            return consumed ? nil : event
        }
    }

    func stopKeyMonitor() {
        if let keyMonitor {
            NSEvent.removeMonitor(keyMonitor)
        }
        keyMonitor = nil
    }

    func handleKeyEvent(_ event: NSEvent, in model: WindowModel, responder: NSResponder? = nil) -> NSEvent? {
        guard event.type == .keyDown, !keymap.isRecordingShortcut else { return event }
        if let textClient = responder as? NSTextInputClient, textClient.hasMarkedText() {
            return event
        }
        guard let combo = KeymapStore.keyCombo(from: event) else { return event }
        let responderKind = WindowModel.responderKind(of: responder)
        let context = model.activeKeyContext(for: responderKind)
        guard let command = keymap.scopedCommand(for: combo, in: context) else { return event }
        // MessageTextView handles bare Return itself so IME composition and Option/Shift newlines stay intact.
        if command == .send, combo.key == "return", combo.modifiers.isEmpty, responderKind == .composerText {
            return event
        }
        // Consume rebound Return combos (such as Control-Return) when Send is disabled so MessageTextView does not insert a newline.
        if command == .send, combo.key == "return", desk.current === model, !desk.can(.send) {
            return nil
        }
        guard desk.current === model, desk.can(command) else { return event }
        if event.isARepeat, command != .previousSession, command != .nextSession {
            return nil
        }
        desk.perform(command)
        return nil
    }

    @objc private func keymapDidChange() {
        applyKeymap()
    }

    func applyKeymap() {
        for (command, item) in commandItems {
            let binding = keymap.binding(for: command)
            item.keyEquivalent = Self.menuKey(for: binding)
            item.keyEquivalentModifierMask = Self.menuFlags(for: binding)
        }
    }

    /// Builds the full menu tree without installing it on `NSApplication`, so tests can check shortcuts.
    func buildMenu() -> (bar: NSMenu, services: NSMenu, windows: NSMenu, help: NSMenu) {
        commandItems = [:]
        let bar = NSMenu()
        let services = NSMenu(title: Copy.Screen.labelServices)
        let windows = NSMenu(title: Copy.Screen.labelWindow)
        let help = NSMenu(title: Copy.Screen.labelHelp)

        add(to: bar, Copy.Screen.labelHypergravity, [
            item(Copy.Screen.labelAboutHypergravity, #selector(about)),
            item(Copy.Updates.menu, #selector(checkUpdates)),
            .separator(),
            item(Copy.Screen.labelSettings2, #selector(settings), ","),
            command(.pair),
            .separator(),
            submenu(services),
            .separator(),
            NSMenuItem(title: Copy.Screen.labelHideHypergravity, action: #selector(NSApplication.hide(_:)), keyEquivalent: "h"),
            hideOthers,
            NSMenuItem(title: Copy.Screen.labelShowAll, action: #selector(NSApplication.unhideAllApplications(_:)), keyEquivalent: ""),
            .separator(),
            NSMenuItem(title: Copy.Screen.labelQuitHypergravity, action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q"),
        ])
        add(to: bar, Copy.Screen.labelFile, [
            command(.newSession), command(.openFolder), command(.ownWindow),
            item(Copy.Slingshot.title, #selector(slingshot)),
            .separator(),
            command(.save),
            .separator(),
            command(.showInFinder), command(.openTerminal),
            .separator(),
            NSMenuItem(title: Copy.Screen.labelCloseWindow, action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w"),
        ])
        add(to: bar, Copy.Screen.labelEdit, [
            item(Copy.Screen.labelUndo, #selector(performUndo(_:)), "z"),
            NSMenuItem(title: Copy.Screen.labelRedo, action: Selector(("redo:")), keyEquivalent: "Z"),
            .separator(),
            NSMenuItem(title: Copy.Screen.labelCut, action: #selector(NSText.cut(_:)), keyEquivalent: "x"),
            NSMenuItem(title: Copy.Screen.labelCopy, action: #selector(NSText.copy(_:)), keyEquivalent: "c"),
            NSMenuItem(title: Copy.Screen.labelPaste, action: #selector(NSText.paste(_:)), keyEquivalent: "v"),
            NSMenuItem(title: Copy.Screen.labelSelectAll, action: #selector(NSText.selectAll(_:)), keyEquivalent: "a"),
            .separator(),
            submenu(find),
            .separator(),
            command(.copyDiff),
        ])
        add(to: bar, Copy.Screen.labelSession, [
            command(.dictate), command(.readAloud), command(.copyLastAnswer),
            command(.send), command(.steerNow), command(.stop),
            .separator(),
            command(.approve), command(.reject),
            .separator(),
            command(.pin), command(.later), command(.archive),
            .separator(),
            command(.rename), command(.delete),
        ])
        add(to: bar, Copy.Screen.labelView, [
            command(.sidebar), command(.listOrder),
            .separator(),
            command(.changes), command(.checks), command(.preview), command(.files), command(.env), command(.plan), command(.agreed), command(.request), command(.agents), command(.terminal),
            .separator(),
            fullScreen,
        ])
        goMenu = NSMenu(title: Copy.Screen.labelGo)
        let goItems = [
            command(.search), command(.decisions), command(.nextWaiting), command(.previousSession), command(.nextSession),
            .separator(),
            command(.findFile), command(.goToLine),
            .separator(),
            command(.project), command(.rules), command(.thisMac),
        ]
        for item in goItems { goMenu.addItem(item) }
        fixedGoItems = goMenu.items.count
        goMenu.delegate = self
        bar.addItem(submenu(goMenu))
        for item in [
            NSMenuItem(title: Copy.Screen.labelMinimize, action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m"),
            NSMenuItem(title: Copy.Screen.labelZoom, action: #selector(NSWindow.performZoom(_:)), keyEquivalent: ""),
            .separator(),
            item(Copy.Screen.labelMainWindow, #selector(mainWindow), "0", [.command, .option]),
            .separator(),
            NSMenuItem(title: Copy.Screen.labelBringAllToFront, action: #selector(NSApplication.arrangeInFront(_:)), keyEquivalent: ""),
        ] { windows.addItem(item) }
        bar.addItem(submenu(windows))
        help.addItem(item(Copy.Screen.labelUseWithYourPhone, #selector(welcome)))
        help.addItem(command(.keyboard))
        bar.addItem(submenu(help))

        return (bar, services, windows, help)
    }

    /// Formats a menu item's key equivalent using the same symbols as `AppCommand.text`.
    static func shortcutText(for item: NSMenuItem) -> String? {
        let key = item.keyEquivalent
        guard !key.isEmpty else { return nil }
        var flags = item.keyEquivalentModifierMask.intersection([.control, .option, .shift, .command])
        // AppKit encodes Shift via uppercase letters (for example, Redo uses "Z" with .command).
        if key.unicodeScalars.count == 1, let scalar = key.unicodeScalars.first,
           CharacterSet.uppercaseLetters.contains(scalar) {
            flags.insert(.shift)
        }
        var text = ""
        if flags.contains(.control) { text += "⌃" }
        if flags.contains(.option) { text += "⌥" }
        if flags.contains(.shift) { text += "⇧" }
        if flags.contains(.command) { text += "⌘" }
        switch key {
        case "\r", "\n": return text + Copy.Screen.labelReturn
        case "\u{8}", "\u{7F}": return text + Copy.Screen.labelDelete2
        case "\t": return text + Copy.Screen.labelTab
        case " ": return text + Copy.Screen.labelSpace
        case "\u{1B}": return text + Copy.Screen.labelEsc
        case "\u{F700}": return text + "↑"
        case "\u{F701}": return text + "↓"
        case "\u{F702}": return text + "←"
        case "\u{F703}": return text + "→"
        default: return text + key.uppercased()
        }
    }

    /// Returns an AppKit menu key equivalent only for global bindings that use Command, Option, or Control.
    nonisolated static func menuKey(for binding: KeyBinding) -> String {
        guard binding.when == .everywhere,
              let key = binding.key,
              let normalized = KeyCombo.normalizeKey(key),
              binding.modifiers.contains(where: \.isShortcutModifier) else {
            return ""
        }
        switch normalized {
        case "return": return "\r"
        case "delete": return "\u{8}"
        case "up": return "\u{F700}"
        case "down": return "\u{F701}"
        case "left": return "\u{F702}"
        case "right": return "\u{F703}"
        case "tab": return "\t"
        case "space": return " "
        case "escape": return "\u{1B}"
        default: return normalized
        }
    }

    nonisolated static func menuFlags(for binding: KeyBinding) -> NSEvent.ModifierFlags {
        guard !menuKey(for: binding).isEmpty else { return [] }
        var flags: NSEvent.ModifierFlags = []
        if binding.modifiers.contains(.command) { flags.insert(.command) }
        if binding.modifiers.contains(.option) { flags.insert(.option) }
        if binding.modifiers.contains(.control) { flags.insert(.control) }
        if binding.modifiers.contains(.shift) { flags.insert(.shift) }
        return flags
    }

    // MARK: - Items

    /// The first ones go to the text in which the cursor stands, which has a bar for them.
    private var find: NSMenu {
        let menu = NSMenu(title: Copy.Screen.labelFind)
        let items: [(String, NSTextFinder.Action, String, NSEvent.ModifierFlags)] = [
            (Copy.Screen.labelFind2, .showFindInterface, "f", .command), (Copy.Screen.labelFindAndReplace, .showReplaceInterface, "f", [.command, .option]),
            (Copy.Screen.labelFindNext, .nextMatch, "g", .command), (Copy.Screen.labelFindPrevious, .previousMatch, "g", [.command, .shift]),
            (Copy.Screen.labelUseSelectionForFind, .setSearchString, "e", .command),
        ]
        for (title, action, key, flags) in items {
            let item = NSMenuItem(title: title, action: #selector(NSResponder.performTextFinderAction(_:)), keyEquivalent: key)
            item.keyEquivalentModifierMask = flags
            item.tag = action.rawValue
            menu.addItem(item)
        }
        menu.addItem(.separator())
        menu.addItem(command(.findWords))
        return menu
    }

    private var hideOthers: NSMenuItem {
        let item = NSMenuItem(title: Copy.Screen.labelHideOthers, action: #selector(NSApplication.hideOtherApplications(_:)), keyEquivalent: "h")
        item.keyEquivalentModifierMask = [.command, .option]
        return item
    }

    private var fullScreen: NSMenuItem {
        let item = NSMenuItem(title: Copy.Screen.labelEnterFullScreen, action: #selector(NSWindow.toggleFullScreen(_:)), keyEquivalent: "f")
        item.keyEquivalentModifierMask = [.command, .control]
        return item
    }

    private func add(to bar: NSMenu, _ title: String, _ items: [NSMenuItem]) {
        let menu = NSMenu(title: title)
        for item in items { menu.addItem(item) }
        bar.addItem(submenu(menu))
    }

    private func submenu(_ menu: NSMenu) -> NSMenuItem {
        let item = NSMenuItem(title: menu.title, action: nil, keyEquivalent: "")
        item.submenu = menu
        return item
    }

    private func item(_ title: String, _ action: Selector, _ key: String = "", _ flags: NSEvent.ModifierFlags = .command) -> NSMenuItem {
        let item = NSMenuItem(title: title, action: action, keyEquivalent: key)
        item.keyEquivalentModifierMask = flags
        item.target = self
        return item
    }

    private func command(_ command: AppCommand) -> NSMenuItem {
        let binding = keymap.binding(for: command)
        let item = item(
            command.title,
            #selector(run(_:)),
            Self.menuKey(for: binding),
            Self.menuFlags(for: binding)
        )
        item.representedObject = command.rawValue
        commandItems[command] = item
        return item
    }

    // MARK: - Doing it

    @objc private func about() { desk.openAbout() }
    @objc private func welcome() { desk.openWelcome() }
    @objc private func checkUpdates() {
        desk.openSettings(.general)
        MacUpdates.shared.check(manual: true)
    }

    @objc private func settings() { desk.openSettings() }
    @objc private func slingshot() { desk.onSlingshot() }
    @objc private func mainWindow() { desk.openMain() }

    @objc private func run(_ item: NSMenuItem) {
        if let command = Self.command(of: item) { desk.perform(command) }
    }

    private enum UndoTarget {
        case responder(NSResponder)
        case manager(UndoManager)
    }

    @objc private func performUndo(_ item: NSMenuItem) {
        switch undoTarget() {
        case let .responder(target):
            NSApplication.shared.sendAction(Self.undoSelector, to: target, from: item)
        case let .manager(manager):
            manager.undo()
        case nil:
            desk.undo(item)
        }
    }

    private func undoTarget() -> UndoTarget? {
        var fallbackManager: UndoManager?
        var blockedManager: UndoManager?
        var candidate = firstResponder()
        while let responder = candidate {
            if responder.responds(to: Self.undoSelector) {
                if let blockedManager, responder.undoManager === blockedManager {
                    return nil
                }
                if Self.responderCanUndo(responder) {
                    return .responder(responder)
                }
                if let fallbackManager, responder.undoManager !== fallbackManager {
                    return .manager(fallbackManager)
                }
                return nil
            }
            if let textView = responder as? NSTextView {
                if !textView.isEditable, blockedManager == nil {
                    blockedManager = textView.undoManager
                } else if fallbackManager == nil,
                          blockedManager == nil,
                          textView.isEditable,
                          textView.allowsUndo,
                          let manager = textView.undoManager,
                          manager.canUndo,
                          Self.responderCanUndo(textView) {
                    // Remember a valid editable text view's UndoManager in case no ancestor implements `undo:`.
                    fallbackManager = manager
                }
            }
            candidate = responder.nextResponder
        }
        return fallbackManager.map(UndoTarget.manager)
    }

    static func responderCanUndo(_ responder: NSResponder) -> Bool {
        if let textView = responder as? NSTextView, !textView.isEditable {
            return false
        }
        guard responder.undoManager?.canUndo == true else { return false }
        let probe = NSMenuItem(title: Copy.Screen.labelUndo, action: undoSelector, keyEquivalent: "z")
        if let validator = responder as? NSMenuItemValidation {
            return validator.validateMenuItem(probe)
        }
        if let validator = responder as? NSUserInterfaceValidations {
            return validator.validateUserInterfaceItem(probe)
        }
        return true
    }

    private func canPerformUndo() -> Bool {
        if undoTarget() != nil { return true }
        let probe = NSMenuItem(title: Copy.Screen.labelUndo, action: #selector(Desk.undo(_:)), keyEquivalent: "z")
        return desk.validateMenuItem(probe)
    }

    @objc private func open(_ item: NSMenuItem) { desk.show(number: item.tag) }

    private static func command(of item: NSMenuItem) -> AppCommand? {
        (item.representedObject as? String).flatMap(AppCommand.init)
    }

    func validateMenuItem(_ item: NSMenuItem) -> Bool {
        if item.action == #selector(performUndo(_:)) {
            return canPerformUndo()
        }
        guard let command = Self.command(of: item) else { return true }
        item.title = desk.title(command)
        return desk.can(command)
    }

    /// The first nine sessions, in the order of the list.
    func menuNeedsUpdate(_ menu: NSMenu) {
        while menu.items.count > fixedGoItems { menu.removeItem(at: fixedGoItems) }
        let sessions = desk.app.groups.all.prefix(9)
        guard !sessions.isEmpty else { return }
        menu.addItem(.separator())
        for (index, session) in sessions.enumerated() {
            let item = item(session.title, #selector(open(_:)), String(index + 1))
            item.tag = index + 1
            menu.addItem(item)
        }
    }
}

extension AppCommand {
    /// Delegates to `MainMenu.menuKey(for:)` so scoped and bare keys stay off menu items.
    var menuKey: String {
        MainMenu.menuKey(for: defaultKeyBinding)
    }

    var menuFlags: NSEvent.ModifierFlags {
        MainMenu.menuFlags(for: defaultKeyBinding)
    }
}
