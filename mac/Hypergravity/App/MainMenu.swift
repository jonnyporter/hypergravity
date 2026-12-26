import AppKit

/// The menu bar menu, made from the list of commands.
@MainActor
final class MainMenu: NSObject, NSMenuItemValidation, NSMenuDelegate {
    private let desk: Desk
    private let goMenu = NSMenu(title: "Go")
    private var fixedGoItems = 0

    init(desk: Desk) {
        self.desk = desk
        super.init()
    }

    func install(in application: NSApplication) {
        let bar = NSMenu()
        let services = NSMenu(title: "Services")
        let windows = NSMenu(title: "Window")
        let help = NSMenu(title: "Help")

        add(to: bar, "Hypergravity", [
            item("About Hypergravity", #selector(about)),
            .separator(),
            item("Settings…", #selector(settings), ","),
            command(.pair),
            .separator(),
            submenu(services),
            .separator(),
            NSMenuItem(title: "Hide Hypergravity", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h"),
            hideOthers,
            NSMenuItem(title: "Show all", action: #selector(NSApplication.unhideAllApplications(_:)), keyEquivalent: ""),
            .separator(),
            NSMenuItem(title: "Quit Hypergravity", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q"),
        ])
        add(to: bar, "File", [
            command(.newSession), command(.openFolder), command(.ownWindow),
            .separator(),
            command(.save),
            .separator(),
            command(.showInFinder), command(.openTerminal),
            .separator(),
            NSMenuItem(title: "Close window", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w"),
        ])
        add(to: bar, "Edit", [
            NSMenuItem(title: "Undo", action: Selector(("undo:")), keyEquivalent: "z"),
            NSMenuItem(title: "Redo", action: Selector(("redo:")), keyEquivalent: "Z"),
            .separator(),
            NSMenuItem(title: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x"),
            NSMenuItem(title: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c"),
            NSMenuItem(title: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v"),
            NSMenuItem(title: "Select all", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a"),
            .separator(),
            submenu(find),
            .separator(),
            command(.copyDiff),
        ])
        add(to: bar, "Session", [
            command(.send), command(.steerNow), command(.stop),
            .separator(),
            command(.approve), command(.reject),
            .separator(),
            command(.rename), command(.delete),
        ])
        add(to: bar, "View", [
            command(.sidebar),
            .separator(),
            command(.changes), command(.checks), command(.files), command(.env), command(.plan),
            .separator(),
            fullScreen,
        ])
        let goItems = [
            command(.search), command(.nextWaiting), .separator(), command(.findFile), command(.goToLine), .separator(), command(.thisMac),
        ]
        for item in goItems { goMenu.addItem(item) }
        fixedGoItems = goMenu.items.count
        goMenu.delegate = self
        bar.addItem(submenu(goMenu))
        for item in [
            NSMenuItem(title: "Minimize", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m"),
            NSMenuItem(title: "Zoom", action: #selector(NSWindow.performZoom(_:)), keyEquivalent: ""),
            .separator(),
            item("Main window", #selector(mainWindow), "0", [.command, .option]),
            .separator(),
            NSMenuItem(title: "Bring all to front", action: #selector(NSApplication.arrangeInFront(_:)), keyEquivalent: ""),
        ] { windows.addItem(item) }
        bar.addItem(submenu(windows))
        help.addItem(item("Use with your phone", #selector(welcome)))
        help.addItem(command(.keyboard))
        bar.addItem(submenu(help))

        application.mainMenu = bar
        application.servicesMenu = services
        application.windowsMenu = windows
        application.helpMenu = help
    }

    // MARK: - Items

    /// The first ones go to the text in which the cursor stands, which has a bar for them.
    private var find: NSMenu {
        let menu = NSMenu(title: "Find")
        let items: [(String, NSTextFinder.Action, String, NSEvent.ModifierFlags)] = [
            ("Find…", .showFindInterface, "f", .command), ("Find and replace…", .showReplaceInterface, "f", [.command, .option]),
            ("Find next", .nextMatch, "g", .command), ("Find previous", .previousMatch, "g", [.command, .shift]),
            ("Use selection for Find", .setSearchString, "e", .command),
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
        let item = NSMenuItem(title: "Hide others", action: #selector(NSApplication.hideOtherApplications(_:)), keyEquivalent: "h")
        item.keyEquivalentModifierMask = [.command, .option]
        return item
    }

    private var fullScreen: NSMenuItem {
        let item = NSMenuItem(title: "Enter full screen", action: #selector(NSWindow.toggleFullScreen(_:)), keyEquivalent: "f")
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
        let item = item(command.title, #selector(run(_:)), command.menuKey, command.menuFlags)
        item.representedObject = command.rawValue
        return item
    }

    // MARK: - Doing it

    @objc private func about() { desk.openAbout() }
    @objc private func welcome() { desk.openWelcome() }
    @objc private func settings() { desk.openSettings() }
    @objc private func mainWindow() { desk.openMain() }

    @objc private func run(_ item: NSMenuItem) {
        if let command = Self.command(of: item) { desk.perform(command) }
    }

    @objc private func open(_ item: NSMenuItem) { desk.show(number: item.tag) }

    private static func command(of item: NSMenuItem) -> AppCommand? {
        (item.representedObject as? String).flatMap(AppCommand.init)
    }

    func validateMenuItem(_ item: NSMenuItem) -> Bool {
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
    /// Return alone belongs to the message box, so the menu does not take it.
    var menuKey: String {
        switch shortcut.key {
        case .return: return self == .send ? "" : "\r"
        case .delete: return "\u{8}"
        default: return String(shortcut.key.character)
        }
    }

    var menuFlags: NSEvent.ModifierFlags {
        var flags: NSEvent.ModifierFlags = []
        if shortcut.modifiers.contains(.command) { flags.insert(.command) }
        if shortcut.modifiers.contains(.option) { flags.insert(.option) }
        if shortcut.modifiers.contains(.control) { flags.insert(.control) }
        if shortcut.modifiers.contains(.shift) { flags.insert(.shift) }
        return flags
    }
}
